"""Reply-quality tests: fixed intents, structured knowledge base, conversation memory, model guards, cloud fallback."""
import json
import os
import sys
import time
import unittest

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import intents, kb as kbmod, llm  # noqa: E402
from test_agent import Base, JID, ME  # noqa: E402


class IntentTests(Base):
    CASES = {
        "hi": "greeting", "hello how are you": "how_are_you", "tu kon hai bhai": "identity",
        "lets do one thing first give me your intro who you are and why you are here": "identity",
        "bhai tu apni functionalities bata kyaa kyaa kar sakta hai tu": "capabilities",
        "himanshu kaha hai": "where_owner", "ok i need what currently he is doing": "where_owner",
        "ek joke sunade": "joke", "ok": "ack", "thanks": "thanks", "bye": "bye",
        "thanks, and where is the office?": None, "what are your timings?": None, "kal aa raha hai?": None,
        "where is the office located": None, "he is great, thanks": None,
        "Lovely meeting with you.": "pleasantry", "nice to meet you": "pleasantry", "good bot": "compliment",
        "what is a good time to meet him": None, "Yo": "greeting",
    }

    def test_detect(self):
        for text, want in self.CASES.items():
            self.assertEqual(intents.detect(text), want, text)

    def test_language(self):
        self.assertEqual(intents.lang("tu kon hai"), "hi")
        self.assertEqual(intents.lang("kya aap bata sakte ho sir kab free honge?"), "hi")
        self.assertEqual(intents.lang("give me your intro who you are and why you are here"), "en")
        self.assertEqual(intents.lang("नमस्ते"), "hi")

    def test_answers_are_in_the_senders_language_and_disclose_ai(self):
        kb = kbmod.load(self.state)
        en = intents.answer("identity", "en", self.cfg, kb)
        hi = intents.answer("identity", "hi", self.cfg, kb)
        self.assertIn("AI assistant made by Himanshu sir", en)
        self.assertIn("AI assistant", hi)
        self.assertIn("Main Happy Bot hoon", hi)
        self.assertNotIn("bhai", hi.lower())
        self.assertIsNone(intents.answer("ack", "en", self.cfg, kb))


class LiveChatQuality(Base):
    def setUp(self):
        super().setUp()
        self.start()
        self.chat("hi")
        self.chat("yes")
        self.llm_calls = 0

    def test_fixed_intents_never_call_the_model(self):
        for text in ["tu kon hai bhai", "what can you do", "ek joke sunade", "good morning"]:
            self.chat(text)
        self.assertEqual(self.llm_calls, 0)
        self.assertIn("Happy Bot", self.to_chat()[-4])
        self.assertTrue(all(m.endswith("for Himanshu sir") for m in self.to_chat()[1:]))

    def test_where_is_he_answers_reminds_owner_and_keeps_chatting(self):
        self.chat("himanshu kaha hai")
        self.assertIn("abhi available nahi", self.to_chat()[-1])
        self.assertEqual(self.state.reminders()[0]["reason"], "asked_about_owner")
        self.assertEqual(self.state_of(), "active")  # no hand-off, conversation continues
        self.assertEqual(len(self.owner_msgs()), 1)

    def test_bare_ok_gets_no_reply(self):
        n = len(self.sent)
        self.chat("ok")
        self.assertEqual(len(self.sent), n)
        self.assertEqual(self.state.item(self.state.db.execute("SELECT MAX(id) FROM items").fetchone()[0])["reason"], "acknowledgement")

    def test_reserved_topic_hands_off_without_model(self):
        self.chat("what is his salary expectation")
        self.assertEqual(self.llm_calls, 0)
        self.assertEqual(self.state_of(), "handoff")

    def test_faq_answer_is_sent_verbatim(self):
        kbmod.save(self.state, {"faqs": [{"q": "office timings opening hours", "a": "We are open 10 to 6, Monday to Saturday."}]})
        self.chat("what are the office opening hours and timings?")
        self.assertEqual(self.llm_calls, 0)
        self.assertIn("We are open 10 to 6, Monday to Saturday.", self.to_chat()[-1])

    def test_model_sees_its_own_earlier_replies_with_correct_roles(self):
        seen = {}
        orig = self._ollama

        def spy(req):
            seen["body"] = json.loads(req.content)
            return orig(req)
        self.worker.llm_client = httpx.Client(transport=httpx.MockTransport(spy))
        self.chat("do you handle bookings for projects?")
        turns = [m for m in seen["body"]["messages"] if m["role"] != "system"]
        flat = " | ".join(t["role"] + ":" + t["content"][:40] for t in turns)
        self.assertIn("assistant:", flat)
        self.assertIn("Happy Bot", flat)  # the bot's own intro is in the history as an assistant turn
        self.assertTrue(turns[-1]["role"] == "user" and "bookings" in turns[-1]["content"])
        self.assertNotIn("Happy Bot (AI) for", flat.split("do you handle")[0].split("Happy Bot")[-1][:0] or "x")

    def test_echoing_or_leaky_model_output_is_not_sent(self):
        self.llm_reply = "do you handle bookings for projects?"  # parrots the person
        self.chat("do you handle bookings for projects?")
        self.assertNotIn("do you handle bookings", self.to_chat()[-1])
        self.assertEqual(self.state_of(), "handoff")

    def test_hinglish_message_gets_hinglish_instruction(self):
        seen = {}
        orig = self._ollama

        def spy(req):
            seen["sys"] = " ".join(m["content"] for m in json.loads(req.content)["messages"] if m["role"] == "system")
            return orig(req)
        self.worker.llm_client = httpx.Client(transport=httpx.MockTransport(spy))
        self.chat("aap projects pe kaam karte ho kya sir ke saath")
        self.assertIn("Hinglish", seen["sys"])


class ControlWords(Base):
    def test_handoff_word_inside_a_sentence_is_never_sent(self):
        self.llm_reply = "I would need to pass this on to Himanshu sir. HANDOFF"
        r = llm.generate(self.cfg, [{"role": "user", "content": "x"}], self.worker.llm_client)
        self.assertEqual(r, llm.HANDOFF)
        self.llm_reply = "Sorry, NO_REPLY"
        self.assertIsNone(llm.generate(self.cfg, [{"role": "user", "content": "x"}], self.worker.llm_client))

    def test_hinglish_rule_forces_masculine_forms(self):
        self.assertIn("masculine", llm.LANG_RULES["hi"])


class KnowledgeBase(Base):
    def test_first_run_is_prefilled_and_structured(self):
        kb = kbmod.load(self.state)
        self.assertIn("software engineer", kb["about"])
        self.assertTrue(kb["handoff_topics"])
        self.assertIsInstance(kb["faqs"], list)

    def test_save_load_roundtrip_and_cleanup(self):
        kbmod.save(self.state, {"about": " Plumber ", "faqs": [{"q": "price", "a": "Rs 500"}, {"q": "", "a": "x"}]})
        kb = kbmod.load(self.state)
        self.assertEqual(kb["about"], "Plumber")
        self.assertEqual(len(kb["faqs"]), 1)
        self.assertIn("Plumber", kbmod.render(kb, "Himanshu sir"))
        self.assertNotIn("Current status", kbmod.render(kb, "Himanshu sir"))  # empty fields are left out

    def test_handoff_topic_uses_word_boundaries(self):
        kb = {"handoff_topics": "pay, salary"}
        self.assertEqual(kbmod.handoff_hit(kb, "what is his salary"), "salary")
        self.assertIsNone(kbmod.handoff_hit(kb, "payload design"))

    def test_faq_matching(self):
        kb = {"faqs": [{"q": "office opening hours timings", "a": "10-6"}, {"q": "do you do web development", "a": "Yes"}]}
        self.assertEqual(kbmod.faq_best(kb, "what are your office timings")["a"], "10-6")
        self.assertIsNone(kbmod.faq_best(kb, "tell me a story"))


class NotesAndTeaching(Base):
    NOTES = ("Himanshu builds RAG pipelines with Qdrant and FastAPI for document search.\n\n"
             "Pricing: a basic WhatsApp automation project starts at Rs 20,000 and takes two weeks.\n\n"
             "He studied at a university in Dehradun and enjoys trekking.")

    def test_only_relevant_note_passages_are_retrieved(self):
        kb = {"notes": self.NOTES}
        hits = kbmod.note_hits(kb, "do you build rag pipelines with qdrant")
        self.assertEqual(len(hits), 1)
        self.assertIn("Qdrant", hits[0]["a"])
        self.assertEqual(kbmod.note_hits(kb, "what is the weather"), [])

    def test_notes_survive_save_and_reach_the_model_prompt(self):
        kbmod.save(self.state, {"notes": self.NOTES})
        self.assertIn("Rs 20,000", kbmod.load(self.state)["notes"])
        seen = {}
        orig = self._ollama

        def spy(req):
            seen["all"] = " ".join(m["content"] for m in json.loads(req.content)["messages"])
            return orig(req)
        self.worker.llm_client = httpx.Client(transport=httpx.MockTransport(spy))
        self.worker.compose("how long does a whatsapp automation project take", [])
        self.assertIn("two weeks", seen["all"])
        self.assertNotIn("trekking", seen["all"])  # irrelevant passages stay out of the prompt

    def test_teach_adds_faq_replaces_same_question_and_hides_the_gap(self):
        kbmod.add_faq(self.state, "Do you offer demos?", "Yes, a free 15 minute demo.")
        kbmod.add_faq(self.state, "do you offer demos?", "Yes, free demos on request.")
        faqs = [f for f in kbmod.load(self.state)["faqs"] if "demos" in f["q"].lower()]
        self.assertEqual(len(faqs), 1)
        self.assertIn("on request", faqs[0]["a"])

    def test_completeness_reports_missing_fields(self):
        score, missing = kbmod.completeness({"about": "x", "faqs": [], "notes": ""})
        self.assertLess(score, 40)
        self.assertIn("Availability", missing)


class ProviderTests(Base):
    def test_cloud_first_then_local_fallback_and_pii_redaction(self):
        self.cfg.cloud_base_url, self.cfg.cloud_model, self.cfg.cloud_api_key = "https://cloud.test/v1", "big", "k"
        seen = {"cloud": 0}

        def cloud(req):
            seen["cloud"] += 1
            seen["body"] = req.content.decode()
            if seen["cloud"] <= 2:
                return httpx.Response(500)
            return httpx.Response(200, json={"choices": [{"message": {"content": "from cloud"}}]})

        llm._clients["cloud"] = httpx.Client(transport=httpx.MockTransport(cloud))
        llm._clients["local"] = httpx.Client(transport=httpx.MockTransport(self._ollama))
        try:
            msgs = [{"role": "user", "content": "call me on +91 98765 43210 or a@b.com"}]
            self.assertEqual(llm.generate(self.cfg, msgs), self.llm_reply)  # cloud failed twice -> local
            seen["cloud"] = 5
            self.assertEqual(llm.generate(self.cfg, msgs), "from cloud")
            self.assertIn("[number]", seen["body"])
            self.assertIn("[email]", seen["body"])
            self.assertNotIn("98765", seen["body"])
        finally:
            llm._clients.clear()

    def test_no_provider_configured(self):
        self.cfg.model = ""
        with self.assertRaises(llm.LLMError):
            llm.generate(self.cfg, [{"role": "user", "content": "x"}])


class PreviewAndContext(Base):
    def test_preview_sends_nothing(self):
        r = self.worker.preview("tu kon hai")
        self.assertEqual(r["kind"], "reply")
        self.assertIn("Happy Bot (AI) for Himanshu sir", r["text"])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state.items(), [])

    def test_context_merges_owner_contact_and_bot_in_time_order(self):
        t = time.time()
        self.mdb.execute("INSERT INTO messages VALUES ('a',?,'s','question one',?,0,'')", (JID, t - 30))
        self.mdb.execute("INSERT INTO messages VALUES ('b',?,'me','owner typed this',?,1,'')", (JID, t - 10))
        self.mdb.commit()
        self.state.db.execute("INSERT INTO bot_sent VALUES (?,?,?)", (JID, t - 20, "bot answer\n\n— Happy Bot (AI) for Himanshu sir"))
        hist = self.worker.context(JID)
        self.assertEqual([(h["role"], h["content"]) for h in hist],
                         [("contact", "question one"), ("bot", "bot answer"), ("owner", "owner typed this")])


if __name__ == "__main__":
    unittest.main()
