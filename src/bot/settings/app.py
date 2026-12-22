from pydantic import BaseModel, SecretStr


class AppConfig(BaseModel):
    token: SecretStr = SecretStr("")
    owner_id: int = 0
