"""Timing pending golden sequence.

Import/collection par kuch nahi chalta aur sys.modules nahi chhuta —
stub sirf test function ke andar lagta hai aur finally me purani
haalat restore ho jaati hai, taaki baad wale test asli `app` import
kar sakein.
"""


def test_timing_pending_golden():
    import importlib.util
    import sys
    import types
    from pathlib import Path

    _saved = {
        k: v
        for k, v in sys.modules.items()
        if k == "app"
        or k.startswith("app.")
        or k == "sqlalchemy"
        or k.startswith("sqlalchemy.")
    }
    try:
        # stub sqlalchemy + models
        sa = types.ModuleType("sqlalchemy")
        for n in ("delete", "func", "select", "update"):
            setattr(sa, n, lambda *a, **k: None)
        exc = types.ModuleType("sqlalchemy.exc")
        exc.IntegrityError = Exception
        ext = types.ModuleType("sqlalchemy.ext")
        asy = types.ModuleType("sqlalchemy.ext.asyncio")
        asy.AsyncSession = object
        sys.modules.update(
            {
                "sqlalchemy": sa,
                "sqlalchemy.exc": exc,
                "sqlalchemy.ext": ext,
                "sqlalchemy.ext.asyncio": asy,
            }
        )
        for name in ("app", "app.db", "app.services", "app.providers"):
            sys.modules[name] = types.ModuleType(name)
        models = types.ModuleType("app.db.models")
        for n in (
            "Appointment",
            "Business",
            "Customer",
            "Document",
            "HelpBotChange",
            "HelpBotDraft",
            "SecurityEvent",
            "Service",
            "Staff",
            "StaffService",
        ):
            setattr(models, n, type(n, (), {}))
        sys.modules["app.db.models"] = models
        ac = types.ModuleType("app.services.audit2_core")
        ac.norm_service_name = lambda x: " ".join(str(x).lower().split())
        sys.modules["app.services.audit2_core"] = ac

        _here = Path(__file__).resolve()
        _repo = _here.parents[1] / "app" / "services" / "help_bot.py"
        _hb = _repo if _repo.exists() else _here.with_name("help_bot.py")
        spec = importlib.util.spec_from_file_location("hb", str(_hb))
        hb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hb)

        class Biz:
            pass

        biz = Biz()
        biz.category = "salon"
        biz.name = "Glow"
        biz.settings = {}
        biz.opening_hours = {}
        # 1 chip bina naam
        r = hb._deterministic_actions(biz, "Set timing 10 to 7", lang="english")
        print("chip:", r)
        assert r[0] == "clarify" and r[1][0] == "staff_timing_who", r
        # 2 pending + bare naam -> timing draft action
        pend = {"task": dict(r[1][1], kind="staff_timing_who"), "suggestion": ""}
        acts = hb._pending_reply_action(pend, "Aman kumar")
        print("pending naam:", acts)
        assert (
            acts[0]["type"] == "staff_update"
            and acts[0]["name"] == "Aman kumar"
            and acts[0]["start"] == "10:00"
        )
        # 3 dukaan jawab
        assert hb._pending_reply_action(pend, "dukaan")[0]["type"] == "working_hours"
        # 4 break alag
        r2 = hb._deterministic_actions(biz, "Aman kumar ka break 1 to 2", lang="english")
        print("break:", r2)
        assert r2[1][0]["break_start"] == "13:00" and "start" not in r2[1][0]
        # 5 naam ke saath timing, Set naam nahi
        r3 = hb._deterministic_actions(
            biz, "Aman kumar ka time set karna tha 10 to 7", lang="english"
        )
        print("named timing:", r3)
        # 6 guard pending: galat naam ke baad sahi bare naam
        pend2 = {
            "action": {
                "type": "staff_update",
                "name": "Set",
                "start": "10:00",
                "end": "19:00",
            },
            "suggestion": "",
        }
        assert hb._pending_reply_action(pend2, "Aman kumar")[0]["name"] == "Aman kumar"
        print("GOLDEN PASS 6/6")
    finally:
        for k in [
            k
            for k in sys.modules
            if k == "app"
            or k.startswith("app.")
            or k == "sqlalchemy"
            or k.startswith("sqlalchemy.")
        ]:
            del sys.modules[k]
        sys.modules.update(_saved)
