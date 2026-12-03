import os
from locust import HttpUser, between, task


class DirectorAPIUser(HttpUser):
    """Realistic multi-project load profile covering auth, timelines, capabilities, and metrics."""

    wait_time = between(0.5, 2.0)

    def on_start(self):
        email = os.getenv("LOCUST_TEST_EMAIL")
        password = os.getenv("LOCUST_TEST_PASSWORD")
        self.headers = {}
        if email and password:
            resp = self.client.post(
                "/api/v1/auth/login",
                data={"username": email, "password": password},
                name="/api/v1/auth/login",
            )
            if resp.status_code == 200:
                token = resp.json().get("access_token")
                if token:
                    self.headers = {"Authorization": f"Bearer {token}"}

    @task(4)
    def check_readiness(self):
        self.client.get("/api/v1/health/ready", name="/api/v1/health/ready")

    @task(3)
    def list_presets_and_capabilities(self):
        self.client.get("/api/v1/rendering/presets", headers=self.headers, name="/api/v1/rendering/presets")
        if self.headers:
            self.client.get(
                "/api/v1/rendering/capabilities",
                headers=self.headers,
                name="/api/v1/rendering/capabilities",
            )

    @task(2)
    def browse_projects_and_metrics(self):
        if not self.headers:
            return
        self.client.get("/api/v1/projects", headers=self.headers, name="/api/v1/projects")
        self.client.get("/api/v1/admin/system/metrics", headers=self.headers, name="/api/v1/admin/system/metrics")
