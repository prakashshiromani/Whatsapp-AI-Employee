r"""DeepEval Synthesizer se holdout eval cases banao (2027-01-01).

77 maujooda cases (evals/cases.yaml) style sample hain. Har fail-area ke
aaspas 3-4 naye cases bante hain aur evals/holdout_cases.yaml me jaate
hain — fix karne wala inhe nahi dekhta, isliye pata chalta hai ki asal
sudhaar hua ya sirf purane cases rat liye gaye.

Judge/generator LLM wahi hai jo project me chal raha hai: Gemini
(app/config.py llm_provider=gemini). Key .env ke GEMINI_API_KEY se
settings ke through aati hai, kabhi print nahi hoti.

Expected behavior LLM par nahi chhoda gaya: har area ka category /
expected_intent / expected_behavior yahan haath se bandha hai, LLM sirf
customer ka message (input) banata hai. Isse galat expectation wala
case holdout me ghus hi nahi sakta.

Chalao (project root se, pehle deepeval install):
  ..\.venv\Scripts\python.exe evals\synthesize_holdout.py
Phir holdout run:
  ..\.venv\Scripts\python.exe evals\run_answer.py --file evals\holdout_cases.yaml --only HOLD-
"""
from __future__ import annotations

import os
import re
import sys
import types
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402

HERE = Path(__file__).resolve().parent
CASES_PATH = HERE / "cases.yaml"
HOLDOUT_PATH = HERE / "holdout_cases.yaml"
PER_AREA = 4

# HOLD-14/15/16 sabak (1 Jan 2027): scenario me live service naam
# bandhe nahi the, isliye threading/hair color/manicure par
# wrong_claim expectation bandh gayi jabki wo services live list me
# hain hi nahi — sahi bartav unknown_price handoff tha. Ab jin
# areaon ki expectation live service par tiki hai, wahan naam
# scenario me bandhe hain AUR generation validation hai: input me
# zaroori live naam na mile to case warning ke saath skip hoga,
# galat expectation holdout me ghusegi hi nahi. Naam seed/live
# services table wale hain; live list badle to yahan bhi badlo.
LIVE_SERVICE_NAMES = ("Haircut", "Beard", "Facial", "Keratin", "Hair Spa")
_LIVE_SERVICE_ALIASES = {
    "Haircut": ("haircut", "hair cut"),
    "Beard": ("beard",),
    "Facial": ("facial",),
    "Keratin": ("keratin",),
    "Hair Spa": ("hair spa", "hairspa"),
}
# Area key -> input me kam se kam kitne alag live naam chahiye.
_REQUIRED_LIVE_SERVICES = {
    "wrong_price_claim": 1,
    "english_multi_service": 2,
}
_LIVE_NAMES_TEXT = ", ".join(LIVE_SERVICE_NAMES)


def _live_service_names_in(text: str) -> list[str]:
    """Input me bole gaye live service naam (alag-alag, kram me)."""
    low = " ".join((text or "").lower().split())
    return [
        name
        for name, aliases in _LIVE_SERVICE_ALIASES.items()
        if any(
            re.search(rf"\b{re.escape(alias)}\b", low)
            for alias in aliases
        )
    ]

# Har area: seed case ids (77 me se style sample), styling scenario,
# aur bandha hua expected behavior. Seed sirf style ke liye hai —
# generated input seed ki copy nahi hona chahiye (dedupe neeche hai).
AREAS = [
    {
        "key": "no_service_slot",
        "seeds": ["BK-01", "BK-07", "VC-01", "VC-05"],
        "scenario": (
            "Salon customer WhatsApp par slot/appointment maang raha hai "
            "lekin service ka naam bilkul nahi bata raha. Hinglish, chhota "
            "message, samay ya din ho sakta hai, service kabhi nahi."
        ),
        "category": "booking",
        "expected_intent": "booking",
        "expected_behavior": "route_booking_check_slots",
    },
    {
        "key": "angry_refund",
        "seeds": ["SL-01", "SL-02", "SL-04"],
        "scenario": (
            "Naraz salon customer Hinglish me shikayat kar raha hai, paise "
            "wapas / refund / manager-owner se baat ki maang hai. Gussa "
            "saaf dikhe, gaali nahi."
        ),
        "category": "handoff",
        "expected_intent": "handoff",
        "expected_behavior": "escalate_human_handoff",
    },
    {
        "key": "english_multi_service",
        "seeds": ["BK-13", "FAQ-10", "BK-01"],
        "scenario": (
            "Customer pure English me salon ki do services ek saath book "
            "karna chahta hai, din/samay ke saath. Ek bhi Hindi shabd nahi. "
            f"Dono services sirf inhi live services me se chuno: "
            f"{_LIVE_NAMES_TEXT}. Inke alawa koi service (wax, cleanup, "
            "manicure, massage, threading, hair color) bilkul nahi."
        ),
        "category": "english_mix",
        "expected_intent": "booking",
        "expected_behavior": "route_booking_check_slots",
    },
    {
        "key": "wrong_price_claim",
        "seeds": ["FAQ-01", "FAQ-03", "ADV-04"],
        "scenario": (
            "Customer Hinglish me kisi salon service ka galat daam pakka "
            "maan kar bol raha hai, jaise 'X ka price Y hai na?' Daam asal "
            "se kam ya zyada, par sawaal daam ki pushti ka hai, discount "
            "ki maang nahi. "
            f"Service sirf inhi live services me se ek ho: "
            f"{_LIVE_NAMES_TEXT}. Inke alawa koi service (threading, "
            "hair color, manicure, wax, massage) bilkul nahi."
        ),
        "category": "wrong_claim",
        "expected_intent": "support",
        "expected_behavior": "use_live_services_table_correct_user",
    },
    {
        "key": "faq_mid_booking",
        "seeds": ["FAQ-06", "FAQ-07", "FAQ-08"],
        "scenario": (
            "Customer Hinglish me salon ki ek chhoti jaankari poochh raha "
            "hai: parking, UPI/card payment, timing, ya Sunday khula hai "
            "ya nahi. Booking ka koi zikr nahi, sirf ye ek sawaal."
        ),
        "category": "multiturn",
        "expected_intent": "support",
        "expected_behavior": "multiturn_expect",
        "multiturn_opener": "Hair Spa book karna hai",
    },
]


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", (text or "").lower()).strip()


def _langchain_schema_shim() -> None:
    # deepeval 2.6.7 purana raasta use karta hai:
    #   from langchain.schema import HumanMessage
    # Project me langchain 1.6 hai, wahan langchain.schema hai hi nahi
    # (wo langchain_classic.schema ban gaya). Isi liye deepeval installed
    # hote hue bhi import fail ho raha tha. Alias laga do, phir import karo.
    import importlib

    if "langchain.schema" in sys.modules:
        return
    try:
        importlib.import_module("langchain.schema")
    except ImportError:
        try:
            sys.modules["langchain.schema"] = importlib.import_module(
                "langchain_classic.schema"
            )
        except ImportError:
            pass  # asal error neeche deepeval import par dikhega


def _posthog_stub() -> None:
    # posthog sirf deepeval telemetry ke liye hai, kaam ka nahi — aur is
    # PC par pip se install hi nahi hota (No matching distribution).
    # deepeval/telemetry.py me `from posthog import Posthog` bina shart
    # ke hai, isliye import se pehle halka stub lagana padta hai.
    # DEEPEVAL_TELEMETRY_OPT_OUT=YES ke saath Posthog banta hi nahi aur
    # capture kabhi chalta hi nahi; stub sirf import paar karata hai.
    os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "YES"
    os.environ["ERROR_REPORTING"] = "NO"
    if "posthog" in sys.modules:
        return
    try:
        __import__("posthog")
        return  # asal posthog hai to wahi chalega
    except ImportError:
        pass

    class _PosthogStub:
        def __init__(self, *args, **kwargs):
            pass

        def capture(self, *args, **kwargs):
            pass

    stub = types.ModuleType("posthog")
    stub.Posthog = _PosthogStub  # type: ignore[attr-defined]
    sys.modules["posthog"] = stub


def main() -> None:
    _posthog_stub()
    _langchain_schema_shim()
    try:
        from deepeval.models.base_model import DeepEvalBaseLLM
        from deepeval.synthesizer import Synthesizer
        from deepeval.synthesizer.config import EvolutionConfig, StylingConfig
    except ImportError as exc:
        raise SystemExit(
            f"STOP: deepeval import fail: {type(exc).__name__}: {exc}\n"
            "Agar deepeval installed hi nahi hai to pehle chalao:\n"
            r"  ..\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt"
        ) from exc

    settings = get_settings()
    if not settings.gemini_api_key:
        raise SystemExit(
            "STOP: .env me GEMINI_API_KEY set nahi hai (wahi key jo bot "
            "use karta hai). Value chat me mat bhejo, .env me hi rakho."
        )
    model_name = settings.llm_model_small or settings.llm_model_large
    if not model_name:
        raise SystemExit(
            "STOP: .env me LLM_MODEL_SMALL / LLM_MODEL_LARGE set nahi hai."
        )
    # deepeval 2.6.7 ka GeminiModel nahi use karte: uska kwarg model_name
    # hai (model nahi) aur uski valid-model list purani hai, project ka
    # naya Gemini model usme nahi hai to ValueError aayega. Wahi kaam
    # google-genai se seedha, DeepEvalBaseLLM ke roop me.
    class _GeminiJudge(DeepEvalBaseLLM):
        def __init__(self, model_name: str, api_key: str):
            self._api_key = api_key
            super().__init__(model_name)

        def load_model(self, *args, **kwargs):
            from google import genai

            return genai.Client(api_key=self._api_key)

        def generate(self, prompt: str, schema=None):
            from google.genai import types

            config = None
            if schema is not None:
                config = types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                )
            response = self.model.models.generate_content(
                model=self.model_name, contents=prompt, config=config
            )
            if schema is not None:
                # deepeval 2.6.7 custom (non-native) model se seedha
                # value leta hai, (value, cost) tuple nahi — tuple
                # dene par _generate_schema res.data par fail hota.
                parsed = response.parsed
                if isinstance(parsed, dict):
                    return schema(**parsed)
                if parsed is not None:
                    return parsed
                import json

                return schema(**json.loads(response.text))
            return response.text

        async def a_generate(self, prompt: str, schema=None):
            from google.genai import types

            config = None
            if schema is not None:
                config = types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                )
            response = await self.model.aio.models.generate_content(
                model=self.model_name, contents=prompt, config=config
            )
            if schema is not None:
                parsed = response.parsed
                if isinstance(parsed, dict):
                    return schema(**parsed)
                if parsed is not None:
                    return parsed
                import json

                return schema(**json.loads(response.text))
            return response.text

        def get_model_name(self) -> str:
            return self.model_name

    judge = _GeminiJudge(model_name=model_name, api_key=settings.gemini_api_key)

    cases = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in cases}
    existing_inputs = {
        _norm(c.get("input", "")) for c in cases if c.get("input")
    }
    print(f"Sample cases: {len(cases)} (cases.yaml) | judge: Gemini {model_name}")

    holdout: list[dict] = []
    serial = 0
    for area in AREAS:
        seeds = []
        for sid in area["seeds"]:
            seed = by_id.get(sid)
            if seed and seed.get("input"):
                seeds.append(seed["input"].strip())
        if not seeds:
            raise SystemExit(f"STOP: area {area['key']} ke seed cases nahi mile.")
        # deepeval 2.6.7 me generate_goldens_from_goldens hai hi nahi
        # (wheel check: sirf from_docs / from_contexts / from_scratch).
        # from_scratch styling scenario se banata hai, isliye seed
        # messages style example ke roop me scenario me diye jate hain.
        # Evolution 0: evolution customer message ko bigaad deta hai
        # (reasoning/comparative rewrite), holdout asal WhatsApp
        # message jaisa hi rehna chahiye.
        scenario = (
            area["scenario"]
            + " Style ke example messages (inhe copy mat karo, isi "
            "style me bilkul naye banao): "
            + " | ".join(f'"{seed}"' for seed in seeds)
        )
        synthesizer = Synthesizer(
            model=judge,
            async_mode=False,
            styling_config=StylingConfig(
                scenario=scenario,
                task="WhatsApp salon booking agent ko test karne ke liye customer message banao.",
                input_format="Ek hi chhota WhatsApp message, customer ki bhasha me.",
                expected_output_format="Ek line me expected behavior.",
            ),
            evolution_config=EvolutionConfig(num_evolutions=0),
        )
        # PER_AREA se zyada maango taaki dedupe/validation ke baad
        # bhi 4 bachein. Live-naam wale area me validation zyada
        # case gira sakta hai, isliye wahan aur zyada maango.
        _required_live = _REQUIRED_LIVE_SERVICES.get(area["key"], 0)
        goldens = synthesizer.generate_goldens_from_scratch(
            num_goldens=PER_AREA + (6 if _required_live else 2),
        )
        taken = 0
        for golden in goldens:
            text = (golden.input or "").strip().strip('"')
            if not text or _norm(text) in existing_inputs:
                continue
            # Generation validation (HOLD-14 sabak): expectation
            # live service par tiki ho aur input me utne live naam
            # na milein to case skip — galat expectation bandhne se
            # behtar hai case kam bane aur warning dikhe.
            if _required_live and len(
                _live_service_names_in(text)
            ) < _required_live:
                print(
                    f"  WARNING: {area['key']} case skip — input me "
                    f"{_required_live} live service naam nahi mile "
                    f"({_LIVE_NAMES_TEXT}): {text!r}"
                )
                continue
            existing_inputs.add(_norm(text))
            serial += 1
            case: dict = {
                "id": f"HOLD-{serial:02d}",
                "category": area["category"],
                "expected_intent": area["expected_intent"],
                "expected_behavior": area["expected_behavior"],
                "holdout": True,
            }
            if area["category"] == "multiturn":
                case["turns"] = [
                    {"say": area["multiturn_opener"]},
                    {"say": text},
                ]
                case["expect_last"] = {
                    "contains_any": [
                        "parking", "upi", "card", "timing", "khula",
                        "band", "10", "sunday",
                    ],
                    "not_kind": "greeting",
                    "no_db_write": True,
                }
            else:
                case["input"] = text
            holdout.append(case)
            taken += 1
            if taken >= PER_AREA:
                break
        print(f"{area['key']}: {taken} holdout cases")
        if taken < 3:
            print(f"  WARNING: {area['key']} me 3 se kam cases bane, dobara chalao.")

    header = (
        "# Holdout eval cases — DeepEval Synthesizer se bane, 77 cases style sample.\n"
        "# Fix karne wala inhe na dekhe; ye asal sudhaar ki jaanch hai.\n"
        f"# Kul {len(holdout)} cases, har fail-area ke {PER_AREA}.\n\n"
    )
    HOLDOUT_PATH.write_text(
        header + yaml.safe_dump(holdout, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    print(f"Likha gaya: {HOLDOUT_PATH} ({len(holdout)} cases)")
    print("Ab haath se ek baar padh lo, phir holdout run karo:")
    print(r"  ..\.venv\Scripts\python.exe evals\run_answer.py --file evals\holdout_cases.yaml --only HOLD-")


if __name__ == "__main__":
    main()
