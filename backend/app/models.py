"""Database tables.

Geometry is stored as GeoJSON (WGS84 / EPSG:4326) in a JSON column so the same
schema works on SQLite and PostgreSQL. Moving to PostGIS later only means
changing `Area.geometry` to a GeoAlchemy2 `Geometry` column.
"""
from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Area(Base):
    """A part of Stockholm, such as a district (stadsdelsområde)."""

    __tablename__ = "areas"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    population: Mapped[int | None]
    geometry: Mapped[dict] = mapped_column(JSON)

    readings: Mapped[list["EnergyReading"]] = relationship(
        back_populates="area", cascade="all, delete-orphan"
    )


class EnergyReading(Base):
    """Energy for one area over one period (one row per month by default)."""

    __tablename__ = "energy_readings"
    __table_args__ = (UniqueConstraint("area_id", "period", "source"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    area_id: Mapped[int] = mapped_column(ForeignKey("areas.id"), index=True)
    period: Mapped[date] = mapped_column(Date, index=True)  # first day of the month
    consumption_kwh: Mapped[float] = mapped_column(Float)
    production_kwh: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(64), default="unknown")

    area: Mapped[Area] = relationship(back_populates="readings")


# ---------------------------------------------------------------------------
# Sites ranked by available power (docs/site-power-schema.md)
# ---------------------------------------------------------------------------
class Site(Base):
    """One physical site. Several listings (websites, brokers) can describe it."""

    __tablename__ = "sites"
    __table_args__ = (UniqueConstraint("match_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # How listings are matched to this site: normalised "city|street address".
    match_key: Mapped[str] = mapped_column(String(255))
    address: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(128), index=True)
    lat: Mapped[float | None]
    lon: Mapped[float | None]
    geo_precision: Mapped[str | None] = mapped_column(String(16))  # None = from listing; address | area
    property_types: Mapped[list] = mapped_column(JSON, default=list)
    is_industrial: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    deal_type: Mapped[str] = mapped_column(String(16), default="unknown")  # rent | sale | both | unknown
    size_min_m2: Mapped[float | None]
    size_max_m2: Mapped[float | None]
    area_name: Mapped[str | None] = mapped_column(String(255))  # district / area as written, e.g. "Akalla, Stockholm"
    # Data work still to do (app.power.todo): "verify", "complete", "extrapolate"; which fields
    # are missing; and why. Recomputed whenever the site is reclassified.
    todo: Mapped[list | None] = mapped_column(JSON)
    missing: Mapped[list | None] = mapped_column(JSON)
    todo_note: Mapped[str | None] = mapped_column(Text)
    # Electricity Maps zone from the coordinates (app.carbon.zones), e.g. "SE-SE3".
    grid_zone: Mapped[str | None] = mapped_column(String(16), index=True)

    listings: Mapped[list["Listing"]] = relationship(back_populates="site", cascade="all, delete-orphan")
    power: Mapped["SitePower | None"] = relationship(back_populates="site", cascade="all, delete-orphan")


class Listing(Base):
    """One advertisement on one website, with its full text."""

    __tablename__ = "listings"

    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    source: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[str | None] = mapped_column(String(128))
    url: Mapped[str] = mapped_column(String(1024), unique=True)
    full_text: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(String(64))
    first_seen: Mapped[datetime] = mapped_column(DateTime)
    last_seen: Mapped[datetime] = mapped_column(DateTime)
    # Optional curated metadata (e.g. from a hand-made sheet), in English.
    published_on: Mapped[date | None] = mapped_column(Date)
    landlord: Mapped[str | None] = mapped_column(String(255))
    summary: Mapped[str | None] = mapped_column(Text)  # short power summary
    note: Mapped[str | None] = mapped_column(Text)  # reviewer's assessment
    # Curator's judgement: the unit is vacant and the tenant gets its whole installed
    # connection, so the connection counts as available today.
    counts_as_available: Mapped[bool | None] = mapped_column(Boolean)
    # From the team's master sheet (app.power.master_sheet): flags such as "transformer",
    # and the sheet's own reading of the connection, kept to check against the classifier.
    power_flags: Mapped[list | None] = mapped_column(JSON)
    sheet_kw: Mapped[float | None] = mapped_column(Float)
    sheet_stated: Mapped[str | None] = mapped_column(String(64))

    site: Mapped[Site] = relationship(back_populates="listings")
    findings: Mapped[list["PowerFinding"]] = relationship(back_populates="listing", cascade="all, delete-orphan")


class PowerFinding(Base):
    """Evidence: one power statement found in a listing, with its sentence."""

    __tablename__ = "power_findings"

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # available | connection | fuse | expansion | unspecified | term | solar | charger | submeter
    value: Mapped[float | None]
    unit: Mapped[str | None] = mapped_column(String(8))
    value_kw: Mapped[float | None]
    expansion_mode: Mapped[str | None] = mapped_column(String(4))  # to | by
    sentence: Mapped[str] = mapped_column(Text)
    extractor_version: Mapped[str] = mapped_column(String(16))

    listing: Mapped[Listing] = relationship(back_populates="findings")


class SitePower(Base):
    """The classification of one site, computed from all its listings' findings."""

    __tablename__ = "site_power"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), primary_key=True)
    category: Mapped[str] = mapped_column(String(24), index=True)
    available_kw: Mapped[float | None] = mapped_column(Float, index=True)
    # How available_kw was found: 'listing' = stated as free today; 'installed_connection' /
    # 'fuse_at_400v' = a curator judged the installed connection of a vacant unit usable.
    available_basis: Mapped[str | None] = mapped_column(String(32))
    blocks_today: Mapped[int | None] = mapped_column(Integer)
    connection_kw: Mapped[float | None]
    fuse_amps: Mapped[int | None]
    expansion_mentioned: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    expansion_mode: Mapped[str | None] = mapped_column(String(4))
    expansion_amount_kw: Mapped[float | None]
    expansion_potential_kw: Mapped[float | None]
    expansion_blocks: Mapped[int | None]
    expansion_timing: Mapped[str | None] = mapped_column(String(128))
    expansion_conditions: Mapped[str | None] = mapped_column(Text)
    evidence_sentence: Mapped[str | None] = mapped_column(Text)
    classified_at: Mapped[datetime] = mapped_column(DateTime)
    extractor_version: Mapped[str] = mapped_column(String(16))
    # Filled in by a person after checking with the owner or grid operator.
    verified_kw: Mapped[float | None]
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    verified_note: Mapped[str | None] = mapped_column(Text)

    site: Mapped[Site] = relationship(back_populates="power")


# ---------------------------------------------------------------------------
# Grid carbon intensity per zone (docs/site-carbon-intensity-spec.md)
# ---------------------------------------------------------------------------
class CarbonRaw(Base):
    """Every API response as received: the audit trail (spec §5)."""

    __tablename__ = "carbon_raw"

    id: Mapped[int] = mapped_column(primary_key=True)
    zone: Mapped[str] = mapped_column(String(16), index=True)
    endpoint: Mapped[str] = mapped_column(String(32))  # latest | history
    fetched_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[int] = mapped_column(Integer)
    body: Mapped[dict | None] = mapped_column(JSON)


class CarbonHistory(Base):
    """Hourly carbon intensity, kept so a long-term average can be built (spec §6)."""

    __tablename__ = "carbon_history"
    __table_args__ = (UniqueConstraint("zone", "measured_at", "emission_factor"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    zone: Mapped[str] = mapped_column(String(16), index=True)
    measured_at: Mapped[datetime] = mapped_column(DateTime, index=True)  # the API's "datetime", UTC
    carbon_intensity: Mapped[float] = mapped_column(Float)  # gCO2eq/kWh
    is_estimated: Mapped[bool | None] = mapped_column(Boolean)
    emission_factor: Mapped[str] = mapped_column(String(32))  # basis: lifecycle | direct | entsoe-lifecycle


class ZoneCarbon(Base):
    """The current figures per zone, joined to sites by Site.grid_zone."""

    __tablename__ = "zone_carbon"

    zone: Mapped[str] = mapped_column(String(16), primary_key=True)
    latest: Mapped[float | None]
    latest_time: Mapped[datetime | None] = mapped_column(DateTime)
    avg_24h: Mapped[float | None]
    min_24h: Mapped[float | None]
    max_24h: Mapped[float | None]
    avg_long_term: Mapped[float | None]
    long_term_days: Mapped[int | None] = mapped_column(Integer)
    is_estimated: Mapped[bool | None] = mapped_column(Boolean)
    emission_factor: Mapped[str | None] = mapped_column(String(32))
    source: Mapped[str | None] = mapped_column(String(32))  # electricitymaps | entsoe
    stale: Mapped[bool] = mapped_column(Boolean, default=False)  # last fetch failed: older values kept
    updated: Mapped[datetime | None] = mapped_column(DateTime)


# ---------------------------------------------------------------------------
# News signals: closures, bankruptcies, layoffs (docs/news-sources.md, app/news)
# ---------------------------------------------------------------------------
class NewsSignal(Base):
    """A place where a large electricity user is closing or cutting back: a lead, not a
    verified connection. One per company and place and event (stories within 14 days merge)."""

    __tablename__ = "news_signals"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(255), index=True)  # fold(actor or name)|fold(place)
    name: Mapped[str] = mapped_column(String(255))
    place: Mapped[str] = mapped_column(String(255))
    lat: Mapped[float | None]
    lon: Mapped[float | None]
    grid_zone: Mapped[str | None] = mapped_column(String(16))
    kind: Mapped[str | None] = mapped_column(String(32))
    what: Mapped[str | None] = mapped_column(Text)
    power_text: Mapped[str | None] = mapped_column(Text)
    power_short: Mapped[str | None] = mapped_column(String(64))
    amps: Mapped[float | None]
    mw: Mapped[float | None]
    power_words: Mapped[bool] = mapped_column(Boolean, default=False)
    heavy: Mapped[bool] = mapped_column(Boolean, default=False)
    area_text: Mapped[str | None] = mapped_column(String(255))
    area_m2: Mapped[float | None]
    availability: Mapped[str] = mapped_column(String(16))
    status: Mapped[str | None] = mapped_column(String(255))
    actor: Mapped[str | None] = mapped_column(String(255))
    event_date: Mapped[str | None] = mapped_column(String(10))  # YYYY-MM-DD from the article
    source_name: Mapped[str | None] = mapped_column(String(255))
    source_url: Mapped[str | None] = mapped_column(String(1024))
    sources: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[int] = mapped_column(Integer, default=0, index=True)
    level: Mapped[str] = mapped_column(String(8))
    # A stored site with the same landlord and town, if any (the signal may be about it).
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id"))
    review: Mapped[str] = mapped_column(String(16), default="new")  # new | checked | rejected
    # Why to be careful: "social_source" (only social media posts), "headline_only" (no article
    # text), "town_only" (placed at the town, not the site), "registered_address" (the company's
    # registered address, which may not be the site).
    flags: Mapped[list | None] = mapped_column(JSON)
    origin: Mapped[str | None] = mapped_column(String(16))  # news | bolagsverket (None: news)
    org_number: Mapped[str | None] = mapped_column(String(16), index=True)  # 556372-6065
    note: Mapped[str | None] = mapped_column(Text)  # evidence and next step (registry signals)
    first_seen: Mapped[datetime] = mapped_column(DateTime)
    last_seen: Mapped[datetime] = mapped_column(DateTime)


class NewsArticle(Base):
    """Every story the agent has judged, so it is never sent to the model twice."""

    __tablename__ = "news_articles"

    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(1024), unique=True)  # as in the feed
    final_url: Mapped[str | None] = mapped_column(String(1024))
    title: Mapped[str] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(255))
    published: Mapped[datetime | None] = mapped_column(DateTime)
    had_text: Mapped[bool] = mapped_column(Boolean, default=False)  # False: headline only
    outcome: Mapped[str] = mapped_column(String(16))  # signal | not_signal | filtered | invalid | error
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("news_signals.id"))
    prompt_version: Mapped[int | None] = mapped_column(Integer)  # None: version 1
    fetched_at: Mapped[datetime] = mapped_column(DateTime)
