"""Example server module - loaded automatically at startup.

Keep MODULE_KEY matching the server's key (default: "chatapp-module-key",
override with the CHATAPP_MODULE_KEY environment variable).
"""
MODULE_KEY = "237867eyw87ety7812y7wye"


def setup(app):
    @app.get("/api/v1/modules/example/ping")
    def example_ping():
        return {"module": "example", "status": "ok"}
