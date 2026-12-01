from xconn import App
from xconn.app import ExecutionMode

from deskconn_share.api import component, purge_forever

app = App()
app.set_execution_mode(ExecutionMode.ASYNC)
app.include_component(component)
app.set_schema_procedure("com.deskconn.share.schema.get")
app.add_event_handler("startup", purge_forever)


def run():
    import os

    from dotenv import load_dotenv
    from xconn import connect
    from xconn._client.types import ClientConfig

    load_dotenv()
    connect(
        "main:app",
        ClientConfig(
            url=os.environ["ROUTER_URL"],
            realm="com.deskconn",
            authid=os.environ["DESKCONN_SHARE_AUTHID"],
            authmethod="cryptosign",
            private_key=os.environ["DESKCONN_SHARE_PRIVATE_KEY"],
        ),
    )


if __name__ == "__main__":
    run()
