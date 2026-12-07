import unittest
from unittest.mock import patch, Mock
import novara_api as api

class LanguageTests(unittest.TestCase):
    def test_requires_auth(self):
        with patch.object(api,"optional_auth_user",return_value=(None,None)):
            self.assertEqual(api.handle_language_preference({"language":"es"})[0],401)
    def test_rejects_invalid_or_other_user(self):
        with patch.object(api,"optional_auth_user",return_value=({"userId":"a"},None)), patch.object(api,"dynamodb_table") as db:
            for body in [{"language":"fr"},{"language":"es","userId":"b"},None]:
                self.assertEqual(api.handle_language_preference(body)[0],400)
            db.assert_not_called()
    def test_saves_only_current_user(self):
        with patch.object(api,"optional_auth_user",return_value=({"userId":"a"},None)), patch.object(api,"dynamodb_table") as db:
            self.assertEqual(api.handle_language_preference({"language":"es"}),(200,{"language":"es"}))
            self.assertEqual(db.return_value.update_item.call_args.kwargs["Key"],{"UserID":"a"})
    def test_normalizes_profile(self):
        self.assertEqual(api.normalize_user({"PreferredLanguage":"es"})["language"],"es")
        self.assertEqual(api.normalize_user({})["language"],"en")
