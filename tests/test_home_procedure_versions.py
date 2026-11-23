from copy import deepcopy

from tests.conftest import OP, Flow


def versions(client):
    home = client.get("/api/v1/home/student", headers=OP).json()
    listing = client.get("/api/v1/procedures", headers=OP).json()
    return (
        home,
        [(p["id"], p["version"]) for p in home["approvedProcedures"]],
        [(p["procedureId"], p["version"]) for p in listing],
    )


def test_home_and_list_latest_selection_does_not_upgrade_existing_session(client):
    flow = Flow(client, procedure_version="1.0.0")
    before = flow.get()
    home, cards, listing = versions(client)
    assert cards == listing == [("kit-distance", "1.1.0")]
    assert home["ongoingSession"]["id"] == flow.id
    assert home["ongoingSession"]["procedureVersion"] == "1.0.0"
    assert flow.get() == before
    assert flow.get()["procedure"]["execution"]["staleAfterMs"] == 5000
    # Historical versions remain explicitly addressable.
    assert (
        client.get("/api/v1/procedures/kit-distance?version=1.0.0", headers=OP).status_code == 200
    )


def test_latest_selection_is_numeric_approved_and_environment_scoped(client):
    svc = client.app.state.service
    original = svc.get("procedure", "kit-distance@1.1.0")
    with svc.db.transaction() as db:
        for version in ("1.9.0", "1.10.0"):
            item = {**deepcopy(original), "version": version, "approvedVersion": version}
            svc.db.put(db, "procedure", f"kit-distance@{version}", item)
        rejected = {**deepcopy(original), "version": "99.0.0", "approval": "draft"}
        svc.db.put(db, "procedure", "kit-distance@99.0.0", rejected)
        elsewhere = {**deepcopy(original), "version": "100.0.0", "environmentId": "other-lab"}
        svc.db.put(db, "procedure", "kit-distance@100.0.0", elsewhere)
    _, cards, listing = versions(client)
    assert cards == listing == [("kit-distance", "1.10.0")]


def test_publishing_new_version_keeps_ongoing_snapshot_and_single_card(client):
    flow = Flow(client, procedure_version="1.0.0")
    before = flow.get()
    svc = client.app.state.service
    current = svc.get("procedure", "kit-distance@1.1.0")
    with svc.db.transaction() as db:
        item = {**deepcopy(current), "version": "2.0.0", "approvedVersion": "2.0.0"}
        svc.db.put(db, "procedure", "kit-distance@2.0.0", item)
    home, cards, listing = versions(client)
    assert cards == listing == [("kit-distance", "2.0.0")]
    assert home["ongoingSession"]["procedureVersion"] == "1.0.0"
    assert flow.get() == before
