"""现有 Prompt 页专用材料与同修订测试。"""
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.constants import ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED
from backend.database import get_db
from backend.schemas.common import ApiResponse
from backend.services import chat_prompt_governance as gov, chat_prompt_preview as lab
from backend.utils.admin_auth import get_current_admin, require_role
from backend.services.memory_prompt_builder import PromptBudgetExceeded
from backend.services.memory_token_budget import BudgetUnverified

router = APIRouter(prefix="/prompt/ordinary")
READ = [require_role("super_admin","ai_trainer","observer")]
WRITE = [require_role("super_admin","ai_trainer")]
Module = Literal["step5","text","voice","memory"]


class Cursor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str | None = Field(None,max_length=64)
    active_version: int = Field(ge=0)


class Changes(Cursor):
    edits: dict[str,str]


class Command(Cursor):
    confirm_text: str
    version: int | None = Field(None,gt=0)


class Test(Cursor):
    module: Module
    mode: Literal["simulate","model"]
    case: str
    confirm_cost: str | None = None
    use_draft: bool = False
    mock: str | None = Field(None,max_length=10000)


def reject(error):
    return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED,message=str(error))


async def run_test(db,user,body):
    try:
        return ApiResponse.ok(data=await lab.compare(db,user,body))
    except gov.Invalid as exc:
        return reject(exc)
    except (BudgetUnverified,PromptBudgetExceeded):
        return reject("计数不可用或超出当前预算，请检查最终渲染与模块限额")
    except Exception:
        return reject("测试未完成，请检查模板、模型和返回结构。未生成通过证据")


@router.get("/{module}",dependencies=READ)
async def state(module:Module,db=Depends(get_db),user=Depends(get_current_admin)):
    key = gov.NAMES[module]
    active,draft,deps = await gov.versions(db,key)
    can_write = user.role in {"super_admin","ai_trainer"}
    values = gov.payload(active)
    saved = gov.payload(draft) if can_write else {}
    data = dict(label=gov.LABELS[key],active_version=active.version if active else 0,dependencies=deps,
                active=gov.fields(key,values),can_write=can_write,cases=lab.CASES,history=[],
                revision=saved.get("_revision"),draft=gov.fields(key,saved) if saved else None,
                tested=bool(saved and not gov.problem(key,saved,deps)),verification=gov.verification(saved) if saved else None)
    if can_write:
        q = gov.select(gov.AdminConfig).where(gov.AdminConfig.config_key==key,
            gov.AdminConfig.is_draft.is_(False)).order_by(gov.AdminConfig.version.desc()).limit(20)
        for item in await db.scalars(q):
            raw = gov.payload(item)
            data["history"].append(dict(version=item.version,active=item.is_active,
                edited_by=item.updated_by,rollback_error=gov.problem(key,raw,deps),fields=gov.fields(key,raw),
                verification=gov.verification(raw)))
    return ApiResponse.ok(data=data)


@router.get("/{module}/preview",dependencies=READ)
async def preview(module:Module,case:str="direct",db=Depends(get_db)):
    try:
        key = gov.NAMES[module]
        selected,budget = await lab.parameters(db,key,await gov.find(db,key))
        result = await lab.preview(case,selected,budget,key)
        return ApiResponse.ok(data=result)
    except gov.Invalid as exc:
        return reject(exc)
    except (ValueError,BudgetUnverified,PromptBudgetExceeded):
        return reject("当前模板或预算不适用于该样例")


@router.put("/{module}/draft",dependencies=WRITE)
async def draft(module:Module,body:Changes,db=Depends(get_db),user=Depends(get_current_admin)):
    try:
        return ApiResponse.ok(data=await gov.save(db,gov.NAMES[module],user,body.active_version,body.revision,body.edits))
    except gov.Invalid as exc:
        return reject(exc)


@router.post("/{module}/{action}",dependencies=WRITE)
async def operate(module:Module,action:Literal["restore","publish","rollback"],body:Command,
                  request:Request,db=Depends(get_db),user=Depends(get_current_admin)):
    try:
        key = gov.NAMES[module]
        if body.confirm_text != "CONFIRM" or (action=="publish") != (body.version is None):
            raise gov.Invalid("请核对目标版本并输入 CONFIRM")
        if action=="restore":
            result = await gov.save(db,key,user,body.active_version,body.revision,restore=body.version)
        else:
            result = await gov.activate(db,key,user,request,body.active_version,body.revision,
                                       body.confirm_text,rollback=body.version)
        return ApiResponse.ok(data=result)
    except gov.Invalid as exc:
        return reject(exc)
