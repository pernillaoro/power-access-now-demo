from app.scoring import AreaPeriodInput, score_areas


def test_scores_scale_from_0_to_100():
    out = score_areas([
        AreaPeriodInput("a", 100, consumption_kwh=1000, production_kwh=0),    # 10 / person
        AreaPeriodInput("b", 100, consumption_kwh=2000, production_kwh=0),    # 20 / person
        AreaPeriodInput("c", 100, consumption_kwh=2000, production_kwh=500),  # 15 / person
    ])
    assert out["a"].need_score == 0
    assert out["b"].need_score == 100
    assert out["c"].need_score == 50


def test_missing_population_gives_no_score():
    out = score_areas([AreaPeriodInput("x", None, 10, 0), AreaPeriodInput("y", 10, 10, 0)])
    assert out["x"].need_score is None
    assert out["y"].need_score == 50
