"""Audit-3 hissa C (admin roz ke kaam) — pure test, FIX nahi.

VM me sqlalchemy/node_modules nahi hai, isliye sirf stdlib pure
module (audit2_core, wa_claim, dashboard_q60, report_core,
mobile_tokens) + file-text saboot. DB/phone/PC wale hisse yahan
PASS nahi mane jate — report me PC-PHONE-BAKI likha jayega.
Jo test FAIL ho, wo admin ko atkane wala asal bug hai.
"""
import re
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class TestPureGuards(unittest.TestCase):
    def test_future_done_blocked(self):
        from app.services.audit2_core import future_done_blocked
        now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        future = now + timedelta(hours=2)
        self.assertIsNotNone(future_done_blocked(future, "completed", now))
        self.assertIsNotNone(future_done_blocked(future, "no_show", now))
        self.assertIsNone(future_done_blocked(future, "cancelled", now))
        self.assertIsNone(future_done_blocked(
            now - timedelta(hours=1), "completed", now))

    def test_sane_and_duplicate_norm(self):
        from app.services.audit2_core import (
            norm_service_name, sane_service_warning)
        self.assertEqual(norm_service_name("  Hair   Spa "), "hair spa")
        self.assertIsNone(sane_service_warning("Haircut", 300, 30))
        self.assertIsNotNone(sane_service_warning("Haircut", 300000, 30))
        self.assertIsNotNone(sane_service_warning("Haircut", 300, 2000))

    def test_wa_claim_proof(self):
        from app.services.wa_claim import (
            approve_claim, proof_matches, set_claim)
        biz = SimpleNamespace(id=7, settings={})
        code = set_claim(biz, "123456789012345")
        self.assertEqual(biz.wa_claim_status, "pending_approval")
        # "Namaste" proof nahi hai — guide jo bhi kahe.
        self.assertFalse(proof_matches(biz, "Namaste"))
        self.assertFalse(proof_matches(biz, "000000" if code != "000000"
                                       else "111111"))
        self.assertTrue(proof_matches(biz, code))
        approve_claim(biz)
        self.assertEqual(biz.wa_phone_number_id, "123456789012345")

    def test_wa_claim_attempt_limit(self):
        from app.services.wa_claim import proof_matches, set_claim
        biz = SimpleNamespace(id=8, settings={})
        code = set_claim(biz, "123456789012346")
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.assertFalse(proof_matches(biz, wrong))
        self.assertFalse(proof_matches(biz, code))  # seema ke baad sahi bhi nahi

    def test_report_upcoming_total_snapshot_first(self):
        from app.api.dashboard_q60 import upcoming_expected_total
        count, total = upcoming_expected_total(
            [(500, 400, 600), (None, 400, 600), (None, None, 600)])
        self.assertEqual((count, total), (3, Decimal("1500")))

    def test_session_15_days(self):
        from app.security.mobile_tokens import refresh_ttl_days
        self.assertEqual(refresh_ttl_days(), 15)


class TestAdminAtkav(unittest.TestCase):
    """Admin akele kar payega ya nahi — file saboot."""

    def test_mobile_wa_proof_code_dikhta_hai(self):
        # Backend code bhejta hai (mobile.py payload wa_claim_code);
        # app ko wo code owner ko dikhana hi hoga, warna claim
        # kabhi approve nahi hoga aur admin atak jayega.
        mobile_ui = read("mobile/src/screens/more/SettingsScreen.tsx") \
            + read("mobile/src/screens/more/SetupReviewScreen.tsx") \
            + read("mobile/src/api/client.ts")
        self.assertIn("wa_claim_code", mobile_ui)

    def test_wa_guide_proof_code_bolti_hai(self):
        # Guide "Namaste bhejo, live ho jayega" bolti hai, par asal
        # niyam 6-ank proof code hai (wa_claim.proof_matches).
        guide = read("app/i18n.py")
        m = re.search(r"'settings\.wa_connect_guide'.*?\n", guide)
        self.assertIsNotNone(m)
        self.assertIn("code", m.group(0).lower())

    def test_draft_card_closed_days_hours_ke_saath_bhi(self):
        # Hours + closed_days dono hon to band din card par dikhe;
        # "!hourRows.length &&" wala gate use chhupa deta hai.
        ui = read("mobile/src/screens/more/HelpBotScreen.tsx")
        self.assertNotIn("!hourRows.length && closedNames.length", ui)

    def test_report_collection_future_confirmed_na_gine(self):
        # Collection = aaya hua paisa. Range ke andar ki future
        # confirmed (aaj shaam/custom aage) collection me nahi,
        # sirf upcoming expected me honi chahiye.
        dash = read("app/api/dashboard.py")
        seg = dash[dash.index("total_revenue = ("):][:1400]
        self.assertRegex(seg, r"starts_at\s*<\s*(now|_now|today_end)")

    def test_google_configured_encryption_bhi(self):
        # Sirf client id/secret ho aur encryption key na ho to
        # setup-pending ki jagah Allow ke baad fail hoga.
        src = read("app/services/google_connect.py")
        seg = src[src.index("def google_configured"):][:400]
        self.assertIn("encryption", seg)

    def test_web_audience_chip_autosave_ya_save_saaf(self):
        # Web par audience chip tap = kuch save nahi, Save button
        # page me bahut neeche hai. Chip ke paas ye saaf hona chahiye
        # ya chip auto-save kare (app jaisa).
        tpl = read("app/templates/settings.html")
        aud = tpl[tpl.index("settings.audience"):][:1200]
        self.assertTrue("data-autosave" in aud or "Save" in aud)


class TestWiringSaboot(unittest.TestCase):
    def test_staff_trash_app_web(self):
        self.assertIn("trash-outline",
                      read("mobile/src/screens/more/SettingsScreen.tsx"))
        self.assertIn("/delete", read("app/templates/settings.html"))
        self.assertIn("staff_delete_history_confirm",
                      read("mobile/src/screens/more/SettingsScreen.tsx"))

    def test_helpbot_warnings_photo_sach(self):
        ui = read("mobile/src/screens/more/HelpBotScreen.tsx")
        self.assertIn("warnings.map", ui)
        svc = read("app/services/help_bot.py")
        self.assertIn("cannot read photos", svc)

    def test_keyboard_pad(self):
        self.assertIn("measureInWindow", read("mobile/src/keyboardPad.ts"))
        self.assertIn("useKeyboardPad",
                      read("mobile/src/screens/more/HelpBotScreen.tsx"))

    def test_logo_retry_aur_initials(self):
        client = read("mobile/src/api/client.ts")
        self.assertIn("refreshTokens()", client)
        self.assertIn("Ini", read("mobile/src/components/BusinessLogo.tsx"))

    def test_google_setup_pending_message(self):
        self.assertIn("google_setup_pending",
                      read("mobile/src/screens/more/SettingsScreen.tsx"))
        self.assertIn("google_setup_pending", read("app/api/mobile.py"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
