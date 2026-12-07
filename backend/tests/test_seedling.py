"""领苗授权与苗批台账场景测试：东坡/西坡/北圃三方交错办理。"""
from __future__ import annotations

import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def seedling_client():
    """每个用例使用独立临时数据库，确保苗批余量互不污染。"""
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    old_db = os.environ.get("WORKBENCH_DB")
    os.environ["WORKBENCH_DB"] = path

    for mod in list(sys.modules):
        if mod.startswith("app"):
            del sys.modules[mod]

    from app.main import app
    client = TestClient(app)
    yield client

    if old_db is not None:
        os.environ["WORKBENCH_DB"] = old_db
    else:
        del os.environ["WORKBENCH_DB"]
    try:
        os.unlink(path)
    except OSError:
        pass


def _create_auth(client, *, area, plan, qty, auth_no=None, batch_no="BATCH-0001"):
    values = {
        "苗批编号": batch_no,
        "接收片区": area,
        "方案编号": plan,
        "授权数量": qty,
    }
    if auth_no:
        values["授权单号"] = auth_no
    return client.post("/api/seedling_authorization", json={"values": values}).json()


def _claim(client, auth_no, **values):
    """领苗办理：走通用动作接口，参数放在 values 里。"""
    return client.post(
        f"/api/seedling_authorization/{_auth_entry(client, auth_no)['id']}/actions",
        json={"action": "开工领用", "values": values},
    ).json()


def _auth_entry(client, auth_no):
    rows = client.get("/api/seedling_authorization?size=200").json()["items"]
    return next(row for row in rows if row["授权单号"] == auth_no)


def _availability(client, batch_no="BATCH-0001"):
    return client.get(f"/api/seedling-availability/{batch_no}").json()


class TestScopeAndQuantity:
    def test_authorization_is_limited_to_batch_area_and_quantity(self, seedling_client):
        created = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=15)
        assert created["ok"] is True
        entry = created["entry"]
        assert entry["有效数量"] == 15
        assert entry["剩余可领数量"] == 15

        # 首批授权 8 株后余量 22 株；西坡又授权 15 株，实际只剩 7 株可授权。
        over = _create_auth(seedling_client, area="南坡方案", plan="CONS-0003", qty=25)
        assert over["ok"] is False
        assert "7" in over["message"]

    def test_east_slope_authorization_cannot_be_used_by_west_slope(self, seedling_client):
        rejected = _claim(seedling_client, "AUTH-0001", 接收片区="西坡方案", 方案编号="CONS-0002")
        assert rejected["ok"] is False
        assert "东坡" in rejected["message"]

        ok = _claim(seedling_client, "AUTH-0001", 接收片区="东坡方案", 方案编号="CONS-0001")
        assert ok["ok"] is True
        assert ok["entry"]["实领数量"] == 8

    def test_same_authorization_cannot_pick_twice(self, seedling_client):
        first = _claim(seedling_client, "AUTH-0001", 领取数量=5)
        assert first["ok"] is True
        second = _claim(seedling_client, "AUTH-0001", 领取数量=5)
        assert second["ok"] is False
        assert _availability(seedling_client)["已出圃数量"] == 5

    def test_new_authorization_needs_real_remaining_quantity(self, seedling_client):
        created = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=15)
        assert created["ok"] is True
        claimed = _claim(seedling_client, created["entry"]["授权单号"], 领取数量=15)
        assert claimed["ok"] is True
        other = _create_auth(seedling_client, area="南坡方案", plan="CONS-0003", qty=8)
        assert other["ok"] is False, "东坡 8 株已出圃后，不能再把同一批 8 株授权给南坡"


class TestIdempotentRetry:
    def test_retry_with_same_key_returns_original_pickup(self, seedling_client):
        first = _claim(
            seedling_client, "AUTH-0001",
            领取数量=8, 运输回执号="RCPT-EAST-01",
        )
        assert first["ok"] is True
        retry = _claim(
            seedling_client, "AUTH-0001",
            领取数量=8, 运输回执号="RCPT-EAST-01",
        )
        assert retry["ok"] is True
        assert "只计一次" in retry["message"]
        records = seedling_client.get("/api/pickup_record").json()["items"]
        assert len(records) == 1
        availability = _availability(seedling_client)
        assert availability["已出圃数量"] == 8
        assert availability["已领用片区"] == ["东坡方案"]

    def test_retry_cannot_restore_revoked_share(self, seedling_client):
        first = _claim(seedling_client, "AUTH-0001", 领取数量=3, 运输回执号="RCPT-1")
        assert first["ok"] is True

        revoked = seedling_client.post(
            "/api/seedling-authorizations/AUTH-0001/revoke", json={}
        ).json()
        assert revoked["ok"] is True
        assert revoked["entry"]["status"] == "已收回"
        assert revoked["entry"]["收回数量"] == 5
        assert revoked["entry"]["实领数量"] == 3

        # 运输班断线重连，凭原回执重试：只能查到最初流水，不能恢复已收回的 5 株。
        retry = _claim(
            seedling_client, "AUTH-0001", 领取数量=3, 运输回执号="RCPT-1"
        )
        assert retry["ok"] is True
        assert "已收回" in retry["message"]
        availability = _availability(seedling_client)
        assert availability["已授权数量"] == 3
        assert availability["已出圃数量"] == 3
        assert availability["可授权数量"] == 30 - 3

        # 新领用必须失败，不能凭重试把收回的份额恢复。
        fresh = _claim(seedling_client, "AUTH-0001", 领取数量=5)
        assert fresh["ok"] is False


class TestInterleavedRevokeAndShipment:
    def test_revoke_then_receipt_keeps_single_receiver(self, seedling_client):
        """东坡已装车、回执迟到，北圃收回授权后再补回执：8 株仍只归东坡。"""
        shipped = _claim(
            seedling_client, "AUTH-0001", 领取数量=8,
            运输回执号="RCPT-EAST-LATE", 出圃岗="出圃岗-东",
        )
        assert shipped["ok"] is True
        assert shipped["entry"]["status"] == "待回报"

        revoked = seedling_client.post(
            "/api/seedling-authorizations/AUTH-0001/revoke", json={}
        ).json()
        assert revoked["ok"] is True
        # 8 株全部已出圃，没有可释放的未领用份额。
        assert revoked["entry"]["收回数量"] == 0
        assert revoked["entry"]["实领数量"] == 8

        receipt = seedling_client.post(
            "/api/seedling-authorizations/AUTH-0001/receipt",
            json={"运输回执号": "RCPT-EAST-LATE"},
        ).json()
        assert receipt["ok"] is True
        assert receipt["entry"]["实领数量"] == 8
        assert receipt["entry"]["status"] == "已收回"
        assert receipt["entry"]["待回报数量"] == 0

        availability = _availability(seedling_client)
        assert availability["已出圃数量"] == 8
        assert availability["已领用片区"] == ["东坡方案"]
        assert availability["可授权数量"] == 22

    def test_revoke_frees_only_unpicked_share(self, seedling_client):
        first = _claim(seedling_client, "AUTH-0001", 领取数量=3)
        assert first["ok"] is True
        revoked = seedling_client.post(
            "/api/seedling-authorizations/AUTH-0001/revoke", json={}
        ).json()
        assert revoked["entry"]["收回数量"] == 5
        assert revoked["entry"]["有效数量"] == 3
        availability = _availability(seedling_client)
        assert availability["可授权数量"] == 27   # 30 - 3
        assert availability["已出圃数量"] == 3

        west = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=27)
        assert west["ok"] is True

    def test_west_cannot_take_east_shipped_quantity(self, seedling_client):
        """东坡 8 株已出圃、台账汇入失败时，西坡仍按实领核算，不能再发同一份 8 株。"""
        # 模拟台账汇入失败：跳过台账汇入，苗批台账仍显示旧余量 22。
        failed = _claim(
            seedling_client, "AUTH-0001", 领取数量=8,
            运输回执号="RCPT-EAST", 跳过台账汇入=True,
        )
        assert failed["ok"] is True
        from app.store import store
        batch = store.rows("nursery_batch")[0]
        assert batch["汇入状态"] == "待汇入"
        assert batch["已出圃数量"] == 0   # 台账没恢复，仍是旧数

        availability = _availability(seedling_client)
        assert availability["台账一致"] is False
        assert availability["已被领用"] is True
        assert availability["已出圃数量"] == 8
        assert availability["可授权数量"] == 22

        # 西坡按台账旧余量申请同一份 8 株：实时核算后只剩 22 株，8 株仍可授权，
        # 但台账不会因为旧数字而多出一份来。
        west = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=8)
        assert west["ok"] is True
        west_claim = _claim(
            seedling_client, west["entry"]["授权单号"], 领取数量=8,
        )
        assert west_claim["ok"] is True   # 真实剩余 22 株，西坡 8 株可以发

        # 东坡 8 株 + 西坡 8 株已出圃，苗批只剩 14 株，再申请 15 株会超出。
        too_many = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=15)
        assert too_many["ok"] is False
        assert "14" in too_many["message"]

    def test_west_request_conflicts_with_stale_ledger(self, seedling_client):
        """台账仍显示旧余量时，西坡超量申请会与台账旧数字冲突并被真实余量拦截。"""
        failed = _claim(
            seedling_client, "AUTH-0001", 领取数量=8,
            运输回执号="RCPT-EAST", 跳过台账汇入=True,
        )
        assert failed["ok"] is True

        # 台账未汇入，仍显示汇入前数字；现场核对应立即看到该批已被东坡领用。
        availability = _availability(seedling_client)
        assert availability["台账一致"] is False
        assert availability["已被领用"] is True
        assert availability["已出圃数量"] == 8

        # 东坡 8 株占用后真实可授权 22 株；西坡申请 23 株与余量冲突，被拒。
        conflict = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=23)
        assert conflict["ok"] is False
        assert "22" in conflict["message"]

        accepted = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=22)
        assert accepted["ok"] is True
        west_claim = _claim(
            seedling_client, accepted["entry"]["授权单号"], 领取数量=22,
        )
        assert west_claim["ok"] is True

        # 核对余量后把两边实领汇入台账：东坡 8 + 西坡 22 = 30，已领完。
        reconciled = seedling_client.post(
            "/api/nursery-batches/BATCH-0001/reconcile", json={}
        ).json()
        assert reconciled["ok"] is True
        assert reconciled["entry"]["已出圃数量"] == 30
        assert reconciled["entry"]["台账一致"] is True
        assert reconciled["entry"]["可授权数量"] == 0

    def test_double_claim_east_before_ledger_recovery_then_west(self, seedling_client):
        """东坡领用后，西坡请求必须立即看到该批已被东坡领用。"""
        east = _claim(
            seedling_client, "AUTH-0001", 领取数量=8,
            运输回执号="RCPT-EAST", 跳过台账汇入=True,
        )
        assert east["ok"] is True

        overview = _availability(seedling_client)
        assert overview["已被领用"] is True
        assert overview["已领用片区"] == ["东坡方案"]
        assert overview["接收方"][0]["实领数量"] == 8
        assert overview["接收方"][0]["status"] == "待回报"

        # 西坡拿 AUTH-0001 领不了：授权单限定东坡。
        west_attempt = _claim(seedling_client, "AUTH-0001", 接收片区="西坡方案")
        assert west_attempt["ok"] is False

        # 西坡自己的申请要按实领后的真实余量核算。
        west_auth = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=22)
        assert west_auth["ok"] is True
        assert west_auth["entry"]["授权数量"] == 22

    def test_receipt_after_revoke_counts_once(self, seedling_client):
        """东坡恢复后给原领苗回执：实领只计一次，撤回不能让西坡拿已出圃数量。"""
        east = _claim(
            seedling_client, "AUTH-0001", 领取数量=8,
            运输回执号="RCPT-EAST", 跳过台账汇入=True,
        )
        assert east["ok"] is True
        pickup_id = seedling_client.get("/api/pickup_record").json()["items"][0]["id"]

        # 现场岗先登记撤回；已出圃的 8 株仍不能被释放。
        revoked = seedling_client.post(
            f"/api/pickup_record/{pickup_id}/actions",
            json={"action": "撤回领苗"},
        ).json()
        assert revoked["ok"] is True
        assert revoked["entry"]["status"] == "已撤回"
        availability = _availability(seedling_client)
        assert availability["已出圃数量"] == 8
        assert availability["可授权数量"] == 22

        receipt = seedling_client.post(
            "/api/seedling-authorizations/AUTH-0001/receipt",
            json={"运输回执号": "RCPT-EAST"},
        ).json()
        assert receipt["ok"] is True
        assert receipt["entry"]["实领数量"] == 8
        assert receipt["entry"]["待回报数量"] == 0

        final = _availability(seedling_client)
        assert final["已出圃数量"] == 8
        assert final["可授权数量"] == 22

        west = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=30)
        assert west["ok"] is False
        west_ok = _create_auth(seedling_client, area="西坡方案", plan="CONS-0002", qty=22)
        assert west_ok["ok"] is True
