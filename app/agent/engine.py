"""Agent loop: LLM proposes JSON actions, ToolLayer executes them, guards vet what is spoken."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from app.adapters.llm import LLMClient, LLMError
from app.agent.guards import check_reply
from app.agent.prompts import system_prompt
from app.agent.session import CallSession, CallState, ConvState
from app.agent.tools import ToolLayer

LLM_RETRY_DELAY = 0.6  # seconds before the single retry of a failed model request (architecture 9); tests set it to 0

# Opening lines always disclose the AI and ask only "am I speaking with the owner of <shop>".
# PROVISIONAL wording: needs native-speaker review before any real call.
GREETINGS = {
    "Hindi": "नमस्ते! मैं मैरिको की AI सहायक बोल रही हूँ। क्या मैं {shop} के मालिक से बात कर रही हूँ?",
    "English": "Hello! I'm Marico's AI assistant. Am I speaking with the owner of {shop}?",
    "Tamil": "வணக்கம்! நான் மரிகோவின் AI உதவியாளர். நான் {shop} உரிமையாளரிடம் பேசுகிறேனா?",
    "Telugu": "నమస్కారం! నేను మారికో AI అసిస్టెంట్‌ని. నేను {shop} యజమానితో మాట్లాడుతున్నానా?",
    "Gujarati": "નમસ્તે! હું મેરિકોની AI સહાયક બોલું છું. શું હું {shop} ના માલિક સાથે વાત કરી રહી છું?",
    "Marathi": "नमस्कार! मी मॅरिकोची AI सहाय्यक बोलत आहे. मी {shop} च्या मालकाशी बोलत आहे का?",
    "Kannada": "ನಮಸ್ಕಾರ! ನಾನು ಮ್ಯಾರಿಕೋದ AI ಸಹಾಯಕ. ನಾನು {shop} ಮಾಲೀಕರೊಂದಿಗೆ ಮಾತನಾಡುತ್ತಿದ್ದೇನೆಯೇ?",
    "Malayalam": "നമസ്കാരം! ഞാൻ മാരികോയുടെ AI അസിസ്റ്റന്റ് ആണ്. ഞാൻ {shop} ഉടമയോടാണോ സംസാരിക്കുന്നത്?",
    "Bengali": "নমস্কার! আমি মারিকোর AI সহকারী বলছি। আমি কি {shop}-এর মালিকের সাথে কথা বলছি?",
    "Odia": "ନମସ୍କାର! ମୁଁ ମାରିକୋର AI ସହାୟକ। ମୁଁ {shop} ର ମାଲିକଙ୍କ ସହ କଥା ହେଉଛି କି?",
}
CONSENT_HINDI = " क्या हम हिंदी में बात कर सकते हैं?"
REASK = {
    "English": "Sorry, I couldn't hear that clearly. Could you say it again?",
    "default": "माफ़ कीजिए, आवाज़ साफ़ नहीं आई। क्या आप दोबारा बोल सकते हैं?",
}
ESCALATE_LINE = {
    "English": "The line is not clear. A representative will call you back shortly. Thank you!",
    "default": "लाइन साफ़ नहीं है। हमारा प्रतिनिधि आपको जल्द कॉल करेगा। धन्यवाद!",
}


@dataclass
class AgentReply:
    text: str
    ended: bool


def parse_action(raw: str) -> dict | None:
    t = raw.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, re.S)
    if m:
        t = m.group(1)
    try:
        obj = json.loads(t)
    except (ValueError, TypeError):
        return None
    if isinstance(obj, dict) and (isinstance(obj.get("say"), str) or isinstance(obj.get("tool"), str)):
        return obj
    return None


class Agent:
    def __init__(self, session: CallSession, llm: LLMClient, max_steps: int = 6, asr_threshold: float = 0.6,
                 max_low_confidence: int = 3, max_llm_failures: int = 3):
        self.session, self.llm, self.tools = session, llm, ToolLayer(session)
        self.messages: list[dict] = []
        self.max_steps, self.asr_threshold = max_steps, asr_threshold
        self.max_low_confidence, self.max_llm_failures = max_low_confidence, max_llm_failures
        self._low_streak = 0
        self._llm_failures = 0
        self._failure_task = False

    # ---- helpers ----------------------------------------------------------
    def _lang_key(self, table: dict) -> str:
        return table.get(self.session.language, table["default"]) if "default" in table else table[self.session.language]

    def _record_say(self, text: str) -> None:
        self.messages.append({"role": "assistant", "content": json.dumps({"say": text}, ensure_ascii=False)})

    def _finish(self, text: str) -> AgentReply:
        s = self.session
        if s.call_state is CallState.WRAP_UP:
            s.end(s.pending_end_reason or "COMPLETED")
            return AgentReply(text, True)
        return AgentReply(text, s.call_state is CallState.ENDED)

    # ---- opening ----------------------------------------------------------
    def open(self) -> str:
        s = self.session
        if s.call_state is CallState.ENDED:
            return ""
        text = GREETINGS.get(s.language, GREETINGS["Hindi"]).format(shop=s.retailer.name)
        if s.language_decision.ask_consent:
            text += CONSENT_HINDI
        s.conv_state = ConvState.IDENTITY
        self._record_say(text)
        s.emit("agent_opening", language=s.language)
        return text

    # ---- turns ------------------------------------------------------------
    def turn(self, user_text: str, asr_confidence: float = 1.0) -> AgentReply:
        s = self.session
        if s.call_state is CallState.ENDED:
            return AgentReply("", True)
        t0 = time.monotonic()
        s.last_user_text = user_text
        if asr_confidence < self.asr_threshold:
            reply = self._low_confidence()
        else:
            self._low_streak = 0
            self.messages.append({"role": "user", "content": user_text})
            reply = self._finish(self._run_llm())
        s.emit("turn", latency_ms=round((time.monotonic() - t0) * 1000, 2), asr_confidence=asr_confidence,
               ended=reply.ended)
        return reply

    def _low_confidence(self) -> AgentReply:
        s = self.session
        self._low_streak += 1
        s.emit("asr_low_confidence", streak=self._low_streak)
        if self._low_streak >= self.max_low_confidence:
            self.tools.execute("escalate_to_human", {"reason": "repeated low-confidence speech recognition",
                                                     "summary": "line unclear; could not understand the retailer"})
            s.wrap_up("ESCALATED_LOW_ASR")
            return self._finish(self._lang_key(ESCALATE_LINE))
        return AgentReply(self._lang_key(REASK), False)

    def _fallback(self) -> str:
        return self._lang_key(REASK)

    def _run_llm(self) -> str:
        s = self.session
        repaired, retries = False, 0
        for _ in range(self.max_steps):
            raw = None
            for attempt in (1, 2):  # one retry: a single transient provider error must not cost the retailer a turn
                t0, provider = time.monotonic(), type(self.llm).__name__
                try:
                    raw = self.llm.complete([{"role": "system", "content": system_prompt(s)}, *self.messages])
                except LLMError:
                    s.emit("llm_call", provider=provider, outcome="error", attempt=attempt,
                           latency_ms=round((time.monotonic() - t0) * 1000, 2))
                    if attempt == 1:
                        time.sleep(LLM_RETRY_DELAY)
                    continue
                s.emit("llm_call", provider=provider, outcome="ok", latency_ms=round((time.monotonic() - t0) * 1000, 2))
                break
            if raw is None:
                return self._llm_failed()
            self._llm_failures = 0
            action = parse_action(raw)
            if action is None:
                if repaired:
                    break
                repaired = True
                s.emit("llm_bad_format")
                self.messages += [{"role": "assistant", "content": raw},
                                  {"role": "user", "content": 'Your reply was not valid. Reply with exactly one JSON object: {"say": "..."} or {"tool": "...", "args": {...}}.'}]
                continue
            if "tool" in action:
                args = action.get("args")
                if not isinstance(args, dict) or not args:
                    # live models often put the arguments beside "tool" instead of inside "args": accept that shape
                    args = {k: v for k, v in action.items() if k not in ("tool", "args", "say")} or args
                result = self.tools.execute(action["tool"], args)
                self.messages += [{"role": "assistant", "content": raw},
                                  {"role": "user", "content": "TOOL_RESULT: " + json.dumps(result, ensure_ascii=False)}]
                continue
            text = action["say"].strip()
            problems = check_reply(text, s.grounded)
            if not problems:
                self._record_say(text)
                return text
            s.emit("guard_blocked", problems=problems)
            if retries >= 2:
                break
            retries += 1
            self.messages += [{"role": "assistant", "content": raw},
                              {"role": "user", "content": "Your reply violated rules: " + "; ".join(problems) + ". Rewrite it without these problems."}]
        return self._fallback()

    def _llm_failed(self) -> str:
        s = self.session
        self._llm_failures += 1
        s.emit("llm_error", consecutive=self._llm_failures)
        if self._llm_failures >= self.max_llm_failures and not self._failure_task:
            self._failure_task = True
            self.tools.execute("create_callback", {"note": "assistant unavailable during call; please call back"})
        return self._fallback()
