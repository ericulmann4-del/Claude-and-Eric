"""Offline tests for the Nov-28 fixes. Run: .venv/bin/python -m pytest tests/test_fixes.py -q"""
import asyncio
import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import db as dbmod  # noqa: E402
import fields  # noqa: E402


def run(coro):
    return asyncio.run(coro)


def test_links_default_is_erics_ref(monkeypatch):
    monkeypatch.delenv("FOMO_REF", raising=False)
    import links
    importlib.reload(links)
    url = links.coin_url("MINT123")
    assert "r=Er42773" in url and "savipww" not in url
    assert links.SIGNUP_URL == "https://fomo.family/r/Er42773"


def test_links_ref_can_be_disabled(monkeypatch):
    monkeypatch.setenv("FOMO_REF", "")
    import links
    importlib.reload(links)
    url = links.coin_url("MINT123")
    assert "r=" not in url
    assert url.startswith("https://fomo.family/coin?address=MINT123&chainId=1399811149")


def test_links_with_own_ref(monkeypatch):
    monkeypatch.setenv("FOMO_REF", "meincode")
    import links
    importlib.reload(links)
    assert "r=meincode" in links.coin_url("MINT123")
    assert links.SIGNUP_URL == "https://fomo.family/r/meincode"
    monkeypatch.delenv("FOMO_REF")
    importlib.reload(links)


def test_lp_needs_real_pool_address():
    report = {"markets": [
        {"pubkey": "POOLADDR", "lp": {"lpLockedPct": 100}},
        {"pubkey": "OTHER", "lp": {"lpLockedPct": 0}},
    ]}
    assert fields.rug_lp_locked_pct(report, "POOLADDR") == 100
    assert fields.rug_lp_locked_pct(report, "pump-amm") is None  # the old bug


def test_dex_pair_prefers_pumpswap():
    pairs = [
        {"dexId": "meteora", "pairAddress": "M", "liquidity": {"usd": 900_000}},
        {"dexId": "pumpswap", "pairAddress": "P", "liquidity": {"usd": 50_000}},
    ]
    assert fields.dex_pool(fields.dex_pair(pairs)) == "P"


def test_settings_survive_restart(tmp_path):
    async def go():
        d = dbmod.DB(tmp_path / "t.db")
        await d.connect()
        import main
        ok, _ = await main.apply_setting(d, "risk.stop_pct", 12)
        assert ok
        ok, _ = await main.apply_setting(d, "desk.mode", "LIVE")
        assert ok
        # simulated restart
        config._settings.clear()
        config._settings.update(config.DEFAULTS)
        config.load_from_db(await dbmod.load_settings(d))
        assert config.stop_pct() == 12
        assert config.mode() == "PAPER"  # never boots into LIVE
    run(go())


def test_decimal_setting_not_truncated():
    ok, _ = config.set_setting("risk.stop_pct", 12.5)
    assert ok and config.stop_pct() == 12.5
    config.set_setting("risk.stop_pct", 6)


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, text, buttons=None, chat_id=None):
        self.sent.append(text)
        return True


def test_live_gate_blocks_without_paper_history(tmp_path):
    async def go():
        d = dbmod.DB(tmp_path / "g.db")
        await d.connect()
        for i in range(6):
            await d.execute("INSERT INTO scans(mint, ts, verdict) VALUES(?, datetime('now'), 'kill')", (f"m{i}",))
        import main
        n = FakeNotifier()
        await main.handle_command("LIVE", "LIVE", 1, d, n)
        assert "LIVE blocked" in n.sent[-1]
        assert config.mode() == "PAPER"
    run(go())


def test_live_bought_creates_position_and_exit_alerts_once(tmp_path, monkeypatch):
    async def go():
        d = dbmod.DB(tmp_path / "l.db")
        await d.connect()
        import main
        from agents import risk
        await d.execute(
            "INSERT INTO signals(mint, ts, price, size_usd, stack_pct, link, mode, status) "
            "VALUES('MINTX', '2026-11-28T10:00:00Z', 1.0, 50, 8, 'x', 'LIVE', 'sent')"
        )

        async def price(_):
            return 1.0
        monkeypatch.setattr(main, "_live_price", price)
        n = FakeNotifier()
        await main.handle_command("callback:bought:MINTX", "", 1, d, n)
        pos = await dbmod.get_open_positions(d)
        assert len(pos) == 1 and pos[0]["mode"] == "LIVE"

        # price crashes -> stop; poll twice, alert must come once
        async def dex(client, mints):
            return {"MINTX": {"priceUsd": "0.5", "liquidity": {"usd": 40000}, "volume": {"m5": 1}}}
        monkeypatch.setattr(risk, "_dex_batch", dex)
        n2 = FakeNotifier()
        await risk.poll_positions(d, n2)
        await risk.poll_positions(d, n2)
        assert len(n2.sent) == 1 and "stop" in n2.sent[0]
    run(go())
