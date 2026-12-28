"""知识库创建参数，文件格式由上传时的解析器识别。"""
from pydantic import BaseModel, ConfigDict, Field


class KnowledgeBaseCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=3000)
    file_type: str = Field(default="pdf", max_length=20)
