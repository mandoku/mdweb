import unittest
from unittest.mock import patch

from app import create_app
from config import TestingConfig
from kanripo_mcp.server import RequestLimits
from starlette.responses import Response
from starlette.testclient import TestClient


class RateLimitTest(unittest.TestCase):
    def test_api_shared_limit(self):
        client = create_app("testing").test_client()
        for _ in range(19):
            self.assertEqual(client.get("/api").status_code, 200)
        self.assertEqual(client.get("/api/v1.0/index").status_code, 200)
        self.assertEqual(client.get("/api").status_code, 429)
        self.assertEqual(client.get("/api/v1.0/index").status_code, 429)
        other = client.get("/api", environ_overrides={"REMOTE_ADDR": "192.0.2.1"})
        self.assertEqual(other.status_code, 200)
        with client.get("/robots.txt") as response:
            self.assertEqual(response.headers["X-RateLimit-Limit"],
                             TestingConfig.RATELIMIT_DEFAULT.split()[0])

    def test_mcp_window(self):
        limits = RequestLimits(Response("ok"))
        client = TestClient(limits)
        with patch("kanripo_mcp.server.time") as clock:
            clock.monotonic.return_value = 100
            for _ in range(20):
                self.assertEqual(client.post("/mcp").status_code, 200)
            clock.monotonic.return_value = 115
            response = client.post("/mcp")
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response.headers["Retry-After"], "45")
            self.assertEqual(limits.consume("another-client"), 0)
            clock.monotonic.return_value = 160
            self.assertEqual(client.post("/mcp").status_code, 200)
