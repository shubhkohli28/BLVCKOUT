import unittest
from unittest.mock import Mock, patch

from scripts.demo import wait_for


class StartupTests(unittest.TestCase):
    @patch("scripts.demo.time.sleep")
    def test_port_accepts_before_service_is_ready(self, sleep):
        check = Mock(side_effect=[ConnectionResetError(), TimeoutError(), True])
        self.assertTrue(wait_for(check, 10, "service health"))
        self.assertEqual(sleep.call_count, 2)

    def test_bad_results_are_not_retried_as_network_errors(self):
        with self.assertRaises(ValueError):
            wait_for(Mock(side_effect=ValueError()), 10, "service health")
