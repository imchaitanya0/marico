"""Builds docs/Marico_AI_Telecalling_Presentation.pptx (5 solution slides + 3 scalability slides). Plain text slides by design."""
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

NAVY, GREY, ACCENT = RGBColor(0x14, 0x2B, 0x4D), RGBColor(0x44, 0x4B, 0x57), RGBColor(0x0B, 0x6E, 0x99)
prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
BLANK = prs.slide_layouts[6]


def text(slide, x, y, w, h, lines, size=18, bold=False, color=GREY):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        head = line.startswith("#")
        p.text = line.lstrip("# ").rstrip()
        p.font.size = Pt(size + 2 if head else size)
        p.font.bold = bold or head
        p.font.color.rgb = ACCENT if head else color
        p.space_after = Pt(7)
    return tb


def slide(tag, title, bullets, size=18):
    s = prs.slides.add_slide(BLANK)
    text(s, 0.6, 0.3, 12, 0.4, [tag.upper()], size=12, bold=True, color=ACCENT)
    text(s, 0.6, 0.65, 12.2, 0.9, [title], size=30, bold=True, color=NAVY)
    ln = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.6), Inches(1.5), Inches(12.1), Inches(0.03))
    ln.fill.solid(); ln.fill.fore_color.rgb = ACCENT; ln.line.fill.background()
    if bullets:
        text(s, 0.6, 1.7, 12.1, 5.4, bullets, size=size)
    return s


def box(s, x, y, w, h, label, fill=RGBColor(0xE8, 0xF1, 0xF8)):
    b = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    b.fill.solid(); b.fill.fore_color.rgb = fill; b.line.color.rgb = ACCENT
    tf = b.text_frame; tf.word_wrap = True
    for i, l in enumerate(label.split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = l; p.alignment = PP_ALIGN.CENTER
        p.font.size = Pt(13 if i else 14); p.font.bold = (i == 0); p.font.color.rgb = NAVY


# ---------------- Solution (5 slides) ----------------
slide("Solution 1 / 5", "AI telecalling agent that takes repeat orders from Marico retailers", [
    "# The problem",
    "Reps cannot call every retailer often enough; orders are lost, reorders are late, and distributor stock is not visible on the call.",
    "# The solution",
    "A voice agent calls the retailer in their own language, verifies who it is, suggests usual items, checks stock, reads the order back, and captures it only after a clear spoken yes.",
    "Anything it cannot handle (discount, complaint, wrong person, do-not-call, repeated failures) becomes a task for a human rep.",
    "# Design principle",
    "The AI talks. Code decides. The model never sets prices, never checks stock itself and never creates an order; fixed business rules do.",
])

s = slide("Solution 2 / 5", "Architecture: one call, end to end", None)
box(s, 0.6, 1.9, 2.3, 1.1, "Retailer\nphone / browser mic")
box(s, 3.3, 1.9, 2.3, 1.1, "Speech to text\nSarvam saaras")
box(s, 6.0, 1.9, 2.6, 1.1, "Agent (LLM)\nGemini: reads, replies")
box(s, 9.0, 1.9, 3.7, 1.1, "Text to speech\nSarvam bulbul")
box(s, 0.6, 3.6, 12.1, 1.2, "Rule layer (code, not AI): identity gate, tool layer, guards, order state machine\nverify identity first; stock cap; price only from price list; read-back plus explicit yes; no promise of delivery date", RGBColor(0xFF, 0xF3, 0xD6))
box(s, 0.6, 5.4, 3.8, 1.2, "PostgreSQL\nretailers, products, stock, orders, tasks, calls, events")
box(s, 4.7, 5.4, 3.8, 1.2, "OMS (order system)\nidempotent outbox, safe retries")
box(s, 8.8, 5.4, 3.9, 1.2, "Human task queue\ncallback, complaint, escalation, DNC")
text(s, 0.6, 3.05, 12, 0.4, ["Speech in  >  text  >  agent proposes an action  >  rule layer approves and executes it  >  reply spoken back"], size=14)
text(s, 0.6, 4.85, 12, 0.4, ["Every decision is written to the database and a timeline of events (latency, tool calls, errors)"], size=14)

slide("Solution 3 / 5", "Technology stack", [
    "# Application:  Python 3, FastAPI backend, browser demo UI (hold-to-talk, live order card, task list)",
    "# AI:  Gemini (gemini-3.5-flash-lite with fallback model) for conversation; model returns JSON: either a reply or a tool call",
    "# Speech:  Sarvam AI saaras:v4 (speech to text) and bulbul:v3 (text to speech); Indian languages and code-mixed Hinglish",
    "# Data:  PostgreSQL 16 (14 tables), embedded for development, any managed PostgreSQL via DATABASE_URL, docker-compose provided",
    "# Reliability:  idempotent order outbox, one automatic LLM retry, safe re-ask on failure, callback task after repeated failures",
    "# Quality:  398 automated tests, 96% coverage, 37 scenarios (19 brief cases + adversarial + noisy speech), 15 failure drills",
    "# Languages in prototype:  10 with voice in and out (Hindi, English, Tamil, Telugu, Kannada, Malayalam, Marathi, Bengali, Gujarati, Odia); Assamese has no voice output, so it falls back to Hindi with the retailer's consent",
], size=17)

slide("Solution 4 / 5", "Key integrations (what is real today, what plugs in next)", [
    "# Live and working now",
    "Sarvam speech-to-text and text-to-speech; Gemini conversation; PostgreSQL storage; rep work-queue API; campaign call-list API; metrics API.",
    "# Behind clean seams, mocked in the prototype",
    "Telephony (SIP / cloud telephony): a CallTransport interface; the browser is the stand-in today.",
    "Distributor stock: live feed replaces the workbook snapshot; stale stock automatically becomes 'subject to distributor confirmation'.",
    "Order system (OMS): the order is already built as an idempotent outbox message; a real OMS client replaces the mock.",
    "CRM / rep app: tasks (callback, complaint, escalation, DNC, insight) are exposed over API for assign, start, complete.",
    "# Security basics",
    "Secrets only in .env, admin API key on write endpoints, no private data before identity is verified, AI disclosure at the start of every call.",
], size=17)

slide("Solution 5 / 5", "Business rules, proof, and honest limits", [
    "# Rules enforced in code (not just in the prompt)",
    "Do-not-call retailers are never dialled  |  identity before any shop data  |  order never exceeds stock  |  price only from price list",
    "Explicit yes after read-back  |  no discount or delivery promises  |  dropped call mid-order creates a callback, never a half order",
    "# Evidence",
    "37 scenarios and 15 failure drills pass on PostgreSQL; a live Hindi voice order (speech in, order saved, speech out) ran end to end at about 6 s per turn.",
    "Off-script live probes: off-topic, loan, prompt injection, unknown product all handled safely.",
    "# Not yet done (stated plainly)",
    "Real phone line, live stock feed and real OMS; free-tier model speed; only Hindi voice tested live; native-speaker review of the greetings.",
], size=17)

# ---------------- Scalability (3 slides) ----------------
slide("Scalability 1 / 3", "From pilot to 5 lakh retailers: the capacity maths", [
    "# What 5 lakh outlets a day means",
    "7.5 lakh call attempts (1.5 per outlet)  >  about 4.1 lakh connected calls  >  about 23,400 call-hours per day",
    "Average 2,340 concurrent calls, but retailers prefer 5-7 pm, so peak is about 4,700; plan for about 6,100 with headroom",
    "# Phased rollout, each phase has an exit gate",
    "P0 Pilot:  200-500 outlets, 5-10 concurrent calls, real telephony and paid AI tiers; A/B against human calls; 4 weeks",
    "P1 Region:  about 25,000 outlets a day, about 300 concurrent; stateless workers, live stock for pilot distributors",
    "P2 Multi-region:  1-2 lakh a day; multi-vendor telephony, regional speech endpoints, native-language QA",
    "P3 National:  5 lakh a day; multi-zone, autoscaling on concurrent calls, campaign spread across calling windows",
    "Assumptions are stated and editable; figures are derived, not measured at that scale.",
], size=17)

slide("Scalability 2 / 3", "How each component scales", [
    "# Call workers:  stateless, about 50-100 calls each, autoscaled; call state in Redis so a worker can fail without dropping the call",
    "# Telephony:  SIP / cloud telephony with several vendors and concurrency caps; compliant caller ID; calls routed by region",
    "# Speech:  streaming STT/TTS, enterprise limits, regional endpoints; pre-rendered audio for greetings and fixed phrases",
    "# LLM:  about 2.6 model requests per turn measured; cut with prompt caching, shorter prompts, a small fast model for routine turns and a larger one only when needed",
    "# Database:  managed PostgreSQL with connection pool, read replica, daily partitions for events and transcripts",
    "# Stock and orders:  stock polled into the database with a timestamp; order outbox through a queue (SQS or Kafka) with backlog alerts",
    "# Campaign scheduler:  priority x calling window x retry rules x per-distributor limits, paced to the concurrency budget",
    "# Languages and geographies:  language and speaker set per retailer; add a language by adding speech codes, a reviewed greeting and test scenarios; route by state to regional endpoints and distributors",
], size=15)

slide("Scalability 3 / 3", "Cost, risks and how we control them", [
    "# Cost (placeholder unit prices, to be replaced by vendor quotes)",
    "About Rs 5 per connected call; about Rs 20 per captured order at 25% conversion; about Rs 21 lakh a day at 5 lakh outlets",
    "Telephony and speech are about 70% of cost, so cached audio, shorter replies and per-second telephony matter more than model choice",
    "# Main risks and mitigations",
    "Telephony capacity and caller-ID reputation:  multi-vendor, ramp slowly, monitor answer rates",
    "LLM rate limits at peak:  paid tier, fallback model, retry then safe re-ask, callback task",
    "Regulation (consent, recording, DND rules):  legal review before any real calling; DNC enforced in code; AI disclosure each call",
    "Language quality in the long tail:  native-speaker review before each language goes live; lower-accuracy languages read numbers back",
    "Stock freshness:  stale data automatically downgrades the promise to 'subject to confirmation'",
    "# Operating the system:  dashboards for latency, error rate, conversion, escalation rate; alerts on provider failures and order backlog",
], size=15)

out = Path(__file__).resolve().parent.parent / "docs" / "Marico_AI_Telecalling_Presentation.pptx"
prs.save(out)
print("saved", out, len(prs.slides), "slides")
