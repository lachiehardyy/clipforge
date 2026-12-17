"""Watermarks go only on the creators and campaigns picked in the watermark editor."""
import db
import rules
from helpers import me, project


def test_watermark_only_on_chosen_creator(client):
    uid = me(client)
    clix = client.post("/api/creators", json={"name": "clix", "platform": "twitch"}).json()
    other = client.post("/api/creators", json={"name": "someoneelse", "platform": "kick"}).json()
    r = client.post("/api/watermarks", data={"name": "BWW", "kind": "text", "text": "Buffalo Wild Wings",
                                             "creator_ids": str(clix["id"]), "campaign_ids": ""})
    assert r.status_code == 200, r.text
    w = r.json()
    assert w["creator_ids"] == [clix["id"]] and w["campaign_ids"] == [] and w["used_by"] == 1
    p_clix = db.q("SELECT * FROM projects WHERE id=?", (project(uid, creator_id=clix["id"]),), one=True)
    p_other = db.q("SELECT * FROM projects WHERE id=?", (project(uid, creator_id=other["id"]),), one=True)
    assert rules.watermark_spec({}, p_clix) is not None
    assert rules.watermark_spec({}, p_other) is None

    # Move it to a campaign instead: the creator loses it, the campaign gets it.
    camp = client.post("/api/campaigns", json={"name": "Clixmas"}).json()
    w = client.patch(f"/api/watermarks/{w['id']}", json={"creator_ids": [], "campaign_ids": [camp["id"]]}).json()
    assert w["creator_ids"] == [] and w["campaign_ids"] == [camp["id"]]
    assert rules.watermark_spec({}, p_clix) is None
    p_camp = db.q("SELECT * FROM projects WHERE id=?", (project(uid, campaign_id=camp["id"]),), one=True)
    assert rules.watermark_spec({}, p_camp) is not None

    # Saving other settings without the lists leaves the picks alone.
    w = client.patch(f"/api/watermarks/{w['id']}", json={"opacity": 0.5}).json()
    assert w["campaign_ids"] == [camp["id"]]
