import pytest

from app.power.classifier import classify, extract_findings, split_sentences


def c(text):
    return classify(text)


# --- The brief's worked example ---------------------------------------------
def test_brief_example():
    r = c("3 MW grid connection, 450 kW available today, expandable to 1 MW after an upgrade.")
    assert r.category == "available_now"
    assert r.available_kw == 450 and r.blocks_today == 4
    assert r.connection_kw == 3000
    assert r.expansion_mentioned and r.expansion_mode == "to"
    assert r.expansion_potential_kw == 1000 and r.expansion_blocks == 10
    assert "after an upgrade" in r.expansion_conditions


def test_brief_example_in_swedish():
    r = c("Anslutning 3 MW, 450 kW tillgängligt idag, kan utökas till 1 MW efter nätförstärkning.")
    assert (r.category, r.available_kw, r.blocks_today) == ("available_now", 450, 4)
    assert (r.expansion_mode, r.expansion_blocks) == ("to", 10)
    assert "efter nätförstärkning" in r.expansion_conditions


# --- Available now ------------------------------------------------------------
@pytest.mark.parametrize("text,kw,blocks", [
    ("Fastigheten har 750 kW ledig effekt idag.", 750, 7),
    ("Tillgänglig effekt: 1,5 MW.", 1500, 15),
    ("Ca 1 500 kW finns att tillgå för hyresgästen.", 1500, 15),
    ("0.8 MW available for a new tenant.", 800, 8),
    ("Elkapacitet: 200 kVA tillgängligt.", 200, 2),
])
def test_available_now(text, kw, blocks):
    r = c(text)
    assert r.category == "available_now"
    assert r.available_kw == pytest.approx(kw)
    assert r.blocks_today == blocks


def test_ranking_order_uses_exact_kw():
    a, b = c("790 kW tillgängligt idag."), c("710 kW tillgängligt idag.")
    assert a.blocks_today == b.blocks_today == 7
    assert a.available_kw > b.available_kw


# --- Below threshold -----------------------------------------------------------
def test_below_threshold_keeps_expansion():
    r = c("Idag finns 60 kW ledigt. Uppsäkring till 250 kW möjlig 2027.")
    assert r.category == "below_threshold"
    assert r.blocks_today == 0 and r.available_kw == 60
    assert r.expansion_mentioned and r.expansion_potential_kw == 250
    assert r.expansion_timing == "2027"


# --- Needs verification ----------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Egen transformator på 800 kVA.",
    "Huvudsäkring 3x250A.",
    "Fastigheten har eget ställverk.",
    "God elkapacitet för produktion.",
    "Anslutningseffekt 2 MW.",
])
def test_needs_verification(text):
    r = c(text)
    assert r.category == "needs_verification"
    assert r.available_kw is None and r.blocks_today is None


def test_fuse_rating_is_recorded():
    r = c("Huvudsäkring 3x250A.")
    assert r.fuse_amps == 250


# --- Excluded ---------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Solcellsanläggning på taket, 120 kW.",
    "Solceller 300 kWp.",
    "Fyra laddboxar à 22 kW för elbilar.",
    "Undermätning av el per hyresgäst.",
])
def test_excluded_when_only_solar_charger_or_submeter(text):
    assert c(text).category == "excluded"


def test_solar_does_not_count_as_available():
    r = c("Solceller ger 200 kW. Ledig effekt idag 400 kW.")
    assert r.available_kw == 400


# --- Expansion: to vs by ------------------------------------------------------------
def test_expansion_by_adds_to_available():
    r = c("300 kW tillgängligt idag. Kan utökas med 2 MW efter nätförstärkning.")
    assert r.expansion_mode == "by"
    assert r.expansion_amount_kw == 2000
    assert r.expansion_potential_kw == 2300 and r.expansion_blocks == 23


def test_expansion_to_is_new_total():
    r = c("300 kW tillgängligt idag. Kan utökas till 2 MW.")
    assert r.expansion_mode == "to"
    assert r.expansion_potential_kw == 2000 and r.expansion_blocks == 20


def test_expansion_without_amount():
    r = c("Elkapaciteten kan utökas efter nätförstärkning.")
    assert r.category == "needs_verification"
    assert r.expansion_mentioned and r.expansion_amount_kw is None


# --- Things that are not power -------------------------------------------------------
def test_energy_units_and_unrelated_text_are_ignored():
    assert c("Förbrukning 120 000 kWh per år. 5 MWh batteri.").category is None
    assert c("Ljus kontorslokal om 300 kvm nära T-banan.").category is None


def test_sentence_split_keeps_decimals_and_abbreviations():
    s = split_sentences("Ca. 1.5 MW finns. Bl.a. lager. Nästa mening!")
    assert s == ["Ca. 1.5 MW finns.", "Bl.a. lager.", "Nästa mening!"]


def test_findings_keep_the_supporting_sentence():
    f = extract_findings("Lokalen ligger centralt. Ledig effekt 500 kW idag.")
    assert f[0].sentence == "Ledig effekt 500 kW idag."


@pytest.mark.parametrize("text", [
    "Under 2028 utökas kommunikationerna ytterligare då en ny tunnelbanestation öppnas.",
    "En bekväm service när kontoret tillfälligt behöver utökas för exempelvis events.",
    "Lokalen har en stark elegant entré.",
])
def test_non_power_sentences_are_ignored(text):
    assert c(text).category is None


@pytest.mark.parametrize("text", [
    "Garage finns i byggnaden (nedfart Åsögatan 106A), maxhöjd 2,0 meter.",
    "Hyr kontorsplatser i ett flexibelt kontor på Drottninggatan 95A.",
    "En välplanerad kontorslokal med ett effektivt upplägg som passar det växande bolaget som vill utöka.",
])
def test_house_numbers_and_effektiv_are_not_power(text):
    assert c(text).category is None


@pytest.mark.parametrize("text,amps", [
    ("Huvudsäkring 160 A.", 160),
    ("Abonnemang 3x63A.", 63),
    ("Elen är säkrad med 250 ampere.", 250),
])
def test_fuse_ratings_with_context(text, amps):
    r = c(text)
    assert r.category == "needs_verification" and r.fuse_amps == amps


# --- Phrasings from real high-power listings (data/raw/lokalguiden_high_power_sv.csv) ---
@pytest.mark.parametrize("text,amps", [
    ("Strömkapacitet: 500 A", 500),
    ("5 markportar 600 A elkapacitet GreenBuilding-certifierad", 600),
    ("Fastigheten har dessutom: 320 A el Fjärrvärme", 320),
    ("Upp till 10 m takhöjd och ca 250 A elkapacitet.", 250),
    ("har brandlarm, tryckluftssystem, kraftanslutning 500A utöver belysning och uttag.", 500),
    ("Kraft via fastighetens 2 egna transformatorer om 1250A respektive 500A.", 1250),
    ("Förstärkt el med 200 amp och förberett för flexibla elinstallationer.", 200),
])
def test_amps_next_to_power_words(text, amps):
    r = c(text)
    assert (r.category, r.fuse_amps) == ("needs_verification", amps)


@pytest.mark.parametrize("text", [
    "Kontor på Industrigatan 12A el. Sveavägen 14 A.",  # "12A el." is an address, not 12 A
    "Lokalen ligger på Storgatan 105A, nära el-bussens hållplats.",
])
def test_addresses_near_el_are_not_amps(text):
    assert c(text).fuse_amps is None


@pytest.mark.parametrize("text", [
    "-Etablerad kraftförsörjning på minst 3000 A med möjlighet att bygga ut.",
    "Kraftanslutning: >500 ampere, med möjlighet att utöka efter behov Hållbarhet: bergvärme och solceller",
])
def test_expansion_after_a_fuse_rating(text):
    r = c(text)
    assert r.category == "needs_verification" and r.expansion_mentioned


def test_additional_mw_is_expansion_by():
    r = c("Fastigheten har tilldelats ytterligare 30 MW effekt som blir spänningssatt 2027.")
    assert r.expansion_mentioned and r.expansion_mode == "by"


def test_additional_without_figure_is_not_expansion():
    r = c("300 kW tillgängligt idag, ytterligare parkering finns.")
    assert r.category == "available_now" and not r.expansion_mentioned


@pytest.mark.parametrize("text", [
    "Lokalen är utrustad med reservkraft, starkström, kyla och UPS-kraftcentral.",
    "Sällsynt 22 kV mellanspänningskabel in till fastigheten.",
    "Hyr en datahall centralt i Kista.",
])
def test_data_centre_and_medium_voltage_terms(text):
    assert c(text).category == "needs_verification"


@pytest.mark.parametrize("types,expected", [
    ("Kontor; Lagerlokal", True), ("Office; Warehouse", True), ("Production premises", True),
    ("Logistics", True), ("Office", False), ("Retail; Office hotel", False),
])
def test_is_industrial_swedish_and_english(types, expected):
    from app.power.classifier import is_industrial
    assert is_industrial(types) is expected


def test_needs_verification_evidence_is_the_strongest_figure():
    r = c("Passar datacenter med reservkraft. Kraft via 2 egna transformatorer om 1250A respektive 500A.")
    assert "1250A" in r.evidence


def test_future_figure_after_expansion_phrase_is_expansion():
    r = c("30 MW Power i Stockholms logistiknav. Efter 2030 finns möjlighet till ännu mer effekt eftersom ny "
          "spänningsstation kommer att vara förberedd för att kunna hantera upp till 150 MW.")
    assert r.connection_kw == 30000
    assert r.expansion_mentioned and r.expansion_potential_kw == 150000 and r.expansion_mode == "to"


def test_figure_before_expansion_phrase_stays_current():
    r = c("Lokalen har 400 kW, kan utökas.")
    assert r.connection_kw == 400 and r.expansion_mentioned and r.expansion_amount_kw is None


# --- English phrasings (curated sheets) ---------------------------------------
@pytest.mark.parametrize("text,amps", [
    ("1 600 A power capacity", 1600),
    ("Listing says 'high voltage 5 700 ampere' – verify figure", 5700),
    ("800 A in the building", 800),
    ("800 A, adapted for power-intensive operations", 800),
    ("Main fuse 500 A", 500),
    ("Electrical panel approx. 300 A", 300),
])
def test_english_current_ratings(text, amps):
    r = c(text)
    assert (r.category, r.fuse_amps) == ("needs_verification", amps)


def test_english_thousands_in_kw_but_not_in_mw():
    assert c("High-voltage subscription 2,300 kW plus two low-voltage subscriptions").connection_kw == 2300
    assert c("Anslutning 1,250 MW.").connection_kw == 1250  # Swedish decimal: 1.25 MW


@pytest.mark.parametrize("text", [
    "Warehouse space with high voltage (no figure given)",
    "Transformer station on site",
    "Land; power can come from a transformer station near the boundary",
])
def test_english_terms_without_figures(text):
    assert c(text).category == "needs_verification"
