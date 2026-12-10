"""Entity-scoped free-text answers — any nested-menu tenant, not spiritual-only.

Guards the failure modes seen in Yamunotri QA that also apply to Jyotirlingas,
projects, products, or any ``{entity}_{topic}`` menu tree:
  * bare topic tags must not steal answers across entities
  * prompt stubs must not answer free-text questions
  * active submenu must scope intent matching
  * question-like free text must not reopen submenus
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch


class TestQuestionLike(unittest.TestCase):
    def test_questions_detected(self):
        from services.menu_hierarchy import is_question_like

        self.assertTrue(is_question_like("Where is Yamunotri Temple located?"))
        self.assertTrue(is_question_like("How can I reach from Dehradun"))
        self.assertTrue(is_question_like("Suggest budget hotels in Janki Chatti."))
        self.assertFalse(is_question_like("Spiritual Guide"))
        self.assertFalse(is_question_like("menu_cd_yamunotri"))
        self.assertFalse(is_question_like("hi"))


class TestConversationEntityPrefix(unittest.TestCase):
    def test_strips_topic_suffix(self):
        from services import menu_hierarchy as mh

        with patch.object(mh, "get_active_submenu", return_value="menu_cd_yamunotri_guide"):
            self.assertEqual(mh.conversation_entity_prefix("wa-1", "t1"), "cd_yamunotri")
        with patch.object(mh, "get_active_submenu", return_value="menu_cd_yamunotri"):
            self.assertEqual(mh.conversation_entity_prefix("wa-1", "t1"), "cd_yamunotri")
        with patch.object(mh, "get_active_submenu", return_value="menu_jy_somnath"):
            self.assertEqual(mh.conversation_entity_prefix("wa-1", "t1"), "jy_somnath")
        with patch.object(mh, "get_active_submenu", return_value=""):
            self.assertEqual(mh.conversation_entity_prefix("wa-1", "t1"), "")


class TestMatchByRulesCumulative(unittest.TestCase):
    def test_entity_plus_topic_beats_shared_topic(self):
        from shared.tenancy.intent_match import match_by_rules

        intents = [
            SimpleNamespace(
                name="other_travel",
                examples=[],
                keywords=["travel", "travel assist"],
            ),
            SimpleNamespace(
                name="cd_yamunotri_travel",
                examples=[],
                keywords=[
                    "yamunotri temple travel",
                    "yamunotri temple travel assist",
                    "yamunotri temple",
                ],
            ),
        ]
        name, score = match_by_rules(
            "How can I travel from Barkot to Janki Chatti near Yamunotri Temple?",
            intents,
        )
        self.assertEqual(name, "cd_yamunotri_travel")
        self.assertGreater(score, 0.5)


class TestAnswerForTextScoping(unittest.TestCase):
    def _intent(self, name, answer, keywords):
        return SimpleNamespace(
            name=name,
            answer=answer,
            keywords=keywords,
            examples=[],
            enabled=True,
        )

    def test_skips_prompt_stub_for_free_text(self):
        from services import intent_answers as ia

        stub = (
            "*Yamunotri Temple — Spiritual Guide*\n\n"
            "Ask your question about spiritual guide at Yamunotri Temple, e.g.\n"
            "_Yamunotri Temple spiritual guide timings_."
        )
        intents = [
            self._intent(
                "cd_yamunotri_guide",
                stub,
                ["yamunotri temple", "yamunotri temple guide"],
            ),
        ]
        profile = SimpleNamespace(
            tenant_id="spiritual",
            intents=intents,
            active_intents=lambda: intents,
        )
        with patch.object(ia, "_profile", return_value=profile), patch(
            "services.menu_hierarchy.conversation_entity_prefix",
            return_value="cd_yamunotri",
        ):
            self.assertIsNone(
                ia.answer_for_text(
                    "wa-1",
                    "Where is Yamunotri Temple located?",
                    tenant_id="spiritual",
                )
            )

    def test_active_entity_scopes_away_from_other_place(self):
        from services import intent_answers as ia

        intents = [
            self._intent(
                "kumbh_travel",
                "Kumbh travel facts go here with enough detail to not be a stub.",
                ["kumbh mela travel", "kumbh mela"],
            ),
            self._intent(
                "cd_yamunotri_travel",
                "Yamunotri travel facts: Janki Chatti is the last motorable point.",
                ["yamunotri temple travel", "yamunotri temple"],
            ),
        ]
        profile = SimpleNamespace(
            tenant_id="spiritual",
            intents=intents,
            active_intents=lambda: intents,
        )
        with patch.object(ia, "_profile", return_value=profile), patch(
            "services.menu_hierarchy.conversation_entity_prefix",
            return_value="cd_yamunotri",
        ):
            ans = ia.answer_for_text(
                "wa-1",
                "How can I travel from Barkot?",
                tenant_id="spiritual",
            )
            self.assertIsNotNone(ans)
            self.assertIn("Yamunotri", ans)
            self.assertNotIn("Kumbh", ans)


class TestSpiritualTopicKeywordsPlaceScoped(unittest.TestCase):
    def test_no_bare_topic_keywords(self):
        from shared.tenancy.defaults import _spiritual_topic_intents, _jyotirling_intents

        for intent in _spiritual_topic_intents("cd_yamunotri", "Yamunotri Temple"):
            for kw in intent["keywords"]:
                self.assertNotEqual(kw, "travel")
                self.assertNotEqual(kw, "prasad")
                self.assertNotEqual(kw, "spiritual guide")
                self.assertNotEqual(kw, "guide")

        for intent in _jyotirling_intents():
            if intent["name"].endswith("_prasad") or intent["name"].endswith("_reach"):
                for kw in intent["keywords"]:
                    self.assertNotEqual(kw, "prasad")
                    self.assertNotEqual(kw, "reach")
                    self.assertNotEqual(kw, "how to reach")


if __name__ == "__main__":
    unittest.main()
