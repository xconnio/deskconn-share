from xconn import App
from xconn.app import ExecutionMode

from deskconn_share.api.share import component as share_component

app = App()
app.set_execution_mode(ExecutionMode.ASYNC)
app.include_component(share_component)
app.set_schema_procedure("com.deskconn.share.schema.get")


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
