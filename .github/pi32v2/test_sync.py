import unittest
from unittest.mock import Mock, patch

import sync


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.head.return_value = "candidate"
        self.api.version.return_value = "1.100.1"
        self.branch = "fork-sync/123-1"

    def prepare(self, contained):
        self.api.contains.side_effect = lambda base, head: head in contained
        return sync.prepare(self.api, "base", "port", "stable", "1.100.1", self.branch)

    def test_no_change_makes_no_ref(self):
        self.api.head.return_value = "base"
        self.assertEqual(self.prepare({"port", "stable"}), "base")
        self.api.create.assert_not_called()
        self.api.merge.assert_not_called()

    def test_each_source_can_advance_independently(self):
        for included, required in [({"port"}, ["stable"]), ({"stable"}, ["port"]), (set(), ["port", "stable"])]:
            with self.subTest(included=included):
                self.api.reset_mock()
                self.assertEqual(self.prepare(included), "candidate")
                self.api.create.assert_called_once_with(self.branch, "base")
                self.assertEqual([call.args for call in self.api.merge.call_args_list],
                                 [(self.branch, head) for head in required])
                self.api.version.assert_called_once_with("candidate")
                self.api.advance.assert_not_called()

    def test_conflict_discards_only_the_candidate(self):
        self.api.merge.side_effect = [None, RuntimeError("conflict")]
        with self.assertRaisesRegex(RuntimeError, "conflict"):
            self.prepare(set())
        self.api.remove.assert_called_once_with(self.branch)
        self.api.advance.assert_not_called()

    def test_wrong_rust_version_discards_the_candidate(self):
        self.api.version.return_value = "1.101.0"
        with self.assertRaisesRegex(RuntimeError, "1.101.0"):
            self.prepare({"port"})
        self.api.remove.assert_called_once_with(self.branch)

    def test_existing_ref_is_never_removed_on_create_error(self):
        self.api.create.side_effect = RuntimeError("already exists")
        with self.assertRaises(RuntimeError):
            self.prepare(set())
        self.api.remove.assert_not_called()

    def test_promotion_uses_exact_tested_sha(self):
        self.api.head.return_value = "base"
        sync.promote(self.api, "base", "tested")
        self.api.advance.assert_called_once_with(sync.DEFAULT, "tested")

    def test_intervening_push_prevents_promotion(self):
        self.api.head.return_value = "other"
        with self.assertRaises(RuntimeError):
            sync.promote(self.api, "base", "tested")
        self.api.advance.assert_not_called()

    @patch("sync.request")
    def test_cleanup_can_be_retried_and_never_removes_other_refs(self, request):
        request.return_value = [{"ref": f"refs/heads/{self.branch}0"}]
        sync.Fork().remove(self.branch)
        self.assertEqual(request.call_count, 1)
        self.assertNotIn("DELETE", request.call_args.args)
        with self.assertRaises(ValueError):
            sync.Fork().remove(sync.DEFAULT)


if __name__ == "__main__":
    unittest.main()
