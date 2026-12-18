from skyhand.live.ax_enrich import enrich_candidates


def test_unnamed_button_gets_nearby_post_text():
    cands = [
        {"role": "AXStaticText", "title": "Cats are great", "x": 40, "y": 90, "w": 300, "h": 24},
        {"role": "AXButton", "title": "", "x": 50, "y": 160, "w": 32, "h": 32},
        {"role": "AXButton", "title": "Share", "x": 100, "y": 160, "w": 32, "h": 32},
    ]
    out = enrich_candidates(cands)
    icon = next(c for c in out if c.get("role") == "AXButton" and c.get("title") != "Share")
    assert "Cats" in (icon.get("context_hint") or "")