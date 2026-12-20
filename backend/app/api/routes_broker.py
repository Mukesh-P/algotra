from fastapi import APIRouter

from ..broker.angel import angel_client

router = APIRouter(prefix="/broker", tags=["broker"])


@router.get("/status")
def status():
    return angel_client.status()


@router.post("/connect")
def connect():
    """Attempt an Angel One login using the credentials in .env."""
    return angel_client.connect()
