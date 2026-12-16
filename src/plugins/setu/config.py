from pydantic import BaseModel


class Config(BaseModel):
    picimagesearch_proxy: str = ""
