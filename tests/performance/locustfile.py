from locust import HttpUser, task, between


class DirectorAPIUser(HttpUser):
    wait_time = between(1, 3)

    @task(3)
    def check_health(self):
        self.client.get("/health")

    @task(2)
    def list_presets(self):
        self.client.get("/api/v1/rendering/presets")

    @task(1)
    def check_auth_me(self):
        self.client.get("/api/v1/auth/me")
