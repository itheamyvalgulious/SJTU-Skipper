from __future__ import annotations

from datetime import date as _date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.permissions import Decision
from core.scheduler import PhaseKey, PhaseRecord, PhaseRef
from core.settings_spec import SettingType


class APIModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class UserInfo(APIModel):
    id: str
    canvas_user_id: str
    login_id: str = ""
    display_name: str = ""
    auth_mode: Literal["canvas", "email"] = "canvas"
    roles: list[str]


class CreditBalances(APIModel):
    stt: int = 0
    llm: int = 0


class AuthLoginRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    canvas_token: str
    canvas_base_url: str = ""


class EmailCodeRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    email: str


class EmailCodeResponse(APIModel):
    ok: bool = True
    email: str
    expires_in: int
    cooldown: int


class EmailLoginRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    code: str


class AuthSessionResponse(APIModel):
    ok: bool = True
    user: UserInfo
    credits: CreditBalances | None
    permissions: list[str]


class RoleMatrixRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    before: dict[str, dict[str, Decision]]
    roles: dict[str, dict[str, Decision]]


class UserRolesRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    before: set[str]
    roles: set[str]


class AdminCreditAdjustRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    bucket: Literal["stt", "llm"]
    delta: int | None = Field(default=None, strict=True)
    balance: int | None = Field(default=None, strict=True)
    reason: str = "admin_adjust"


class PlatformLLMUpdateRequest(APIModel):
    provider_id: str | None = None
    base_url: str | None = None
    api: str | None = None
    api_key: str | None = None
    models: dict[str, Any] | None = None
    roles: dict[str, str] | None = None


class PoolInfo(APIModel):
    id: str
    title: str = ""
    default_limit: int = 1
    limit: int = 1
    used: int = 0


class ClassSummary(APIModel):
    class_id: str = ""
    title: str = ""
    course_id: str | None = ""


class CourseSummary(APIModel):
    course_id: str
    name: str = ""


class PoolStatus(PoolInfo):
    pass


class SchedulerState(APIModel):
    pools: list[PoolInfo] = Field(default_factory=list)
    phase_order: list[PhaseKey] = Field(default_factory=list)
    phases: list[PhaseRecord] = Field(default_factory=list)


class BootstrapResponse(APIModel):
    plugins: list[str] = Field(default_factory=list)
    classes: list[ClassSummary] = Field(default_factory=list)
    courses: list[CourseSummary] = Field(default_factory=list)
    scheduler: SchedulerState = Field(default_factory=SchedulerState)
    user: UserInfo
    permissions: list[str]
    credits: CreditBalances | None = None


class ReorderPhasesRequest(APIModel):
    order: list[PhaseRef]


class CourseAction(APIModel):
    action: Literal["input.open_class"]
    value: ClassSource


class ClassSource(APIModel):
    id: str
    kind: Literal["live", "recording"]
    course: str
    name: str
    label: str
    videos: list[str] = Field(default_factory=list)
    live_id: str | None = None


class CourseClassNode(APIModel):
    id: str
    label: str
    subtitle: str = ""
    action: CourseAction
    live: bool = False


class CourseNode(APIModel):
    id: str
    course_id: str
    loaded: bool = False
    label: str
    deletable: bool = False
    children: list[CourseClassNode] = Field(default_factory=list)


class CourseTreeResponse(APIModel):
    classes: list[ClassSummary] = Field(default_factory=list)
    tree: list[CourseNode] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class StartClassRequest(APIModel):
    auto_note: bool = True


class ManualSourceRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    source: str
    kind: Literal["live", "recording"] = "recording"
    auto_note: bool = True
    course_id: str = ""


class CalendarDateIn(APIModel):
    """A calendar date as structured parts — never a timezone-bearing string.

    The canonical wire form is ``{"year": int, "month": int, "day": int}``.
    A strictly zero-padded ``YYYY-MM-DD`` string is still accepted as a
    legacy input shim and parsed into parts here; datetimes are rejected.
    """

    model_config = ConfigDict(extra="forbid")
    year: int
    month: int
    day: int

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_iso_string(cls, value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip()
            parts = text.split("-")
            if (
                len(parts) != 3
                or [len(p) for p in parts] != [4, 2, 2]
                or not all(p.isdigit() for p in parts)
            ):
                raise ValueError("日期格式无效，应为 YYYY-MM-DD 或 {year, month, day}")
            return {
                "year": int(parts[0]),
                "month": int(parts[1]),
                "day": int(parts[2]),
            }
        return value

    @model_validator(mode="after")
    def _must_exist(self) -> CalendarDateIn:
        _date(self.year, self.month, self.day)  # rejects e.g. Feb 30
        return self

    def to_date(self) -> _date:
        return _date(self.year, self.month, self.day)


class SemesterReviewRequest(APIModel):
    instruction: str | None = None
    class_ids: list[str] | None = None
    start_date: CalendarDateIn | None = None
    end_date: CalendarDateIn | None = None
    auto_sync_canvas: bool = True


class CanvasSyncMaterialsRequest(APIModel):
    file_ids: list[int] | None = None


class DocumentVideoRange(APIModel):
    video_number: int
    start: float
    end: float


class DocEntry(APIModel):
    key: str
    title: str
    path: str
    phase: str
    source_kind: Literal["published", "chunk", "draft"]
    step_id: str | None = None
    start: float | None = None
    end: float | None = None
    video_ranges: list[DocumentVideoRange] = Field(default_factory=list)


class ClassDocumentsResponse(APIModel):
    published: list[DocEntry] = Field(default_factory=list)
    chunks: list[DocEntry] = Field(default_factory=list)
    drafts: list[DocEntry] = Field(default_factory=list)
    visual_only: bool = False
    visual_only_reason: str = ""


class DocumentContentResponse(APIModel):
    markdown: str = ""
    graph_versions: dict[str, str] = Field(default_factory=dict)
    qa_items: list[QAItem] = Field(default_factory=list)
    readonly: bool = False


class QAItem(APIModel):
    id: str
    parent_qa_id: str | None = None
    target_path: str = ""
    anchor_quote: str = ""
    before: str = ""
    after: str = ""
    question: str = ""
    answer: str = ""
    intensity: Literal["instant", "research"] = "instant"
    status: Literal["pending", "done", "error"] = "pending"
    collapsed: bool = False


class NoteGenerateRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str | None = None


class AskRequest(APIModel):
    question: str
    parent_qa_id: str | None = None
    target_path: str = ""
    anchor_quote: str = ""
    before: str = ""
    after: str = ""
    intensity: Literal["instant", "research"] = "instant"


class CollapseRequest(APIModel):
    collapsed: bool


class TranscriptSegment(APIModel):
    start: float
    end: float
    text: str


class BoardEntry(TranscriptSegment):
    image_path: str | None = None


class STTFeedResponse(APIModel):
    class_id: str
    entries: list[TranscriptSegment] = Field(default_factory=list)
    items: list[TranscriptSegment] = Field(default_factory=list)


class VLMFeedResponse(APIModel):
    class_id: str
    entries: list[BoardEntry] = Field(default_factory=list)
    items: list[BoardEntry] = Field(default_factory=list)


class SettingOption(APIModel):
    value: Any
    label: str


class SettingVisibility(APIModel):
    key: str
    values: list[Any]


class SettingItem(APIModel):
    key: str
    label: str
    type: SettingType
    default: Any = None
    nullable: bool = False
    group: str
    section: str = ""
    description: str = ""
    options: list[SettingOption] = Field(default_factory=list)
    order: float = 0
    placeholder: str = ""
    hidden: bool = False
    readonly: bool = False
    visible_when: SettingVisibility | None = None


class SettingsGroup(APIModel):
    name: str
    items: list[SettingItem] = Field(default_factory=list)


class SettingsResponse(APIModel):
    groups: list[SettingsGroup] = Field(default_factory=list)
    values: dict[str, Any] = Field(default_factory=dict)


class SettingsUpdateRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)


class ModelDef(APIModel):
    id: str = Field(min_length=1)
    name: str | None = None
    api: str | None = None
    baseUrl: str | None = None
    reasoning: bool | None = None
    input: list[Literal["text", "image"]] | None = None
    contextWindow: int | None = None
    maxContextWindow: int | None = None
    maxTokens: int | None = None
    cost: dict[str, float] | None = None
    headers: dict[str, str] | None = None
    compat: dict[str, Any] | None = None
    thinking: dict[str, Any] | None = None


class LLMProvider(APIModel):
    id: str
    api: str
    auth: Literal["apiKey", "oauth", "none"]
    baseUrl: str
    configured: bool
    source: Literal["config", "project", "platform", "byok"]
    models: list[ModelDef]


class LLMRoleDefinition(APIModel):
    id: str
    title: str
    input: list[Literal["text", "image"]]


class LLMResolvedRole(APIModel):
    provider: str
    model: str
    thinkingLevel: str | None = None


class LLMRoleError(APIModel):
    selector: str
    error: str


class LLMLoginState(APIModel):
    provider: str
    uri: str
    code: str
    valid_for: float


class LLMCatalogResponse(APIModel):
    providers: list[LLMProvider] = Field(default_factory=list)
    role_definitions: list[LLMRoleDefinition] = Field(default_factory=list)
    definitions: dict[str, Any] = Field(default_factory=dict)
    definition_schema: dict[str, Any] = Field(default_factory=dict)
    selectors: dict[str, str] = Field(default_factory=dict)
    roles: dict[str, LLMResolvedRole] = Field(default_factory=dict)
    role_errors: dict[str, LLMRoleError] = Field(default_factory=dict)
    login: LLMLoginState | None = None
    login_status: str = ""


class ProviderSaveRequest(APIModel):
    id: str = Field(min_length=1)
    base_url: str | None = None
    baseUrl: str | None = None
    api: str | None = None
    auth: Literal["apiKey", "oauth", "none"] | None = None
    models: list[ModelDef] | None = None
    headers: dict[str, str] | None = None
    compat: dict[str, Any] | None = None
    modelOverrides: dict[str, dict[str, Any]] | None = None


class LLMConfigurationRequest(APIModel):
    models: dict[str, Any]
    roles: dict[str, Any]


class LLMProviderRequest(APIModel):
    provider: str = Field(min_length=1)


class LLMLoginRequest(LLMProviderRequest):
    force: bool = False


class LLMModelsRequest(LLMProviderRequest):
    models: list[ModelDef]


class LLMRoleRequest(APIModel):
    role: str = Field(min_length=1)
    selector: str = Field(min_length=1)


class LLMCredentialsRequest(LLMProviderRequest):
    api_key: str = Field(min_length=1)


class LLMDiscoverResponse(APIModel):
    base_url: str
    models: list[ModelDef]


class LLMLoginResponse(APIModel):
    ok: bool
    message: str = ""
    login: LLMLoginState | None = None
    login_status: str = ""


class LearningUpsertRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    topic: str
    level: str = ""
    evidence: str = ""


class PreferenceCreateRequest(APIModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["ask", "notes"]
    text: str


class PreferenceResolveRequest(APIModel):
    accept: bool


class ExecutionBlock(APIModel):
    id: str
    kind: str
    status: str
    scene_id: str | None = None
    error: str | None = None
    text: str | None = None
    name: str | None = None
    arguments: Any = None
    result: Any = None
    seconds: float | None = None


class ExecutionAgent(APIModel):
    id: str
    name: str
    role: str
    can_message: bool
    blocks: list[ExecutionBlock] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)


class AgentLogSession(APIModel):
    session_id: str
    scope_kind: Literal["class", "course"] = "class"
    class_id: str
    phase: str
    step_id: str


class AgentLogResponse(APIModel):
    state: str
    agents: dict[str, ExecutionAgent] = Field(default_factory=dict)


class AgentMessageRequest(APIModel):
    agent_id: str
    message: str


class WSEvent(APIModel):
    type: Literal[
        "scheduler.updated",
        "scheduler.progress",
        "agent.log.updated",
        "reader.updated",
        "stt.updated",
        "vlm.updated",
        "settings.updated",
        "quota.updated",
        "toast",
        "access.updated",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)
