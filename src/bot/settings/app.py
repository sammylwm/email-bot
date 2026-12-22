from pydantic import BaseModel, Field, PositiveInt, SecretStr


class AppConfig(BaseModel):
    token: SecretStr = Field(min_length=1)
    owner_id: PositiveInt
