from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.scheduler import FileSpec, TaskState
from core.settings_spec import SettingType


class APIModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class UserInfo(APIModel):
    id: str
    canvas_user_id: str
    login_id: str = ""
    display_name: str = ""
    auth_mode: Literal["canvas", "email"] = "canvas"
    is_admin: bool = False
    status: str = "active"


class CreditBalances(APIModel):
    stt: int = 0
    llm: int = 0


class AuthLoginRequest(APIModel):
    canvas_token: str
    canvas_base_url: str = ""


class EmailCodeRequest(APIModel):
    email: str


class EmailCodeResponse(APIModel):
    ok: bool = True
    email: str
    expires_in: int
    cooldown: int


class EmailLoginRequest(APIModel):
    email: str
    code: str


class AuthSessionResponse(APIModel):
    ok: bool = True
    user: UserInfo
    credits: CreditBalances


class AdminCreditAdjustRequest(APIModel):
    bucket: Literal["stt", "llm"]
    delta: int | None = None
    balance: int | None = None
    reason: str = "admin_adjust"


class ScopeModel(APIModel):
    kind: Literal["class", "course"] = "class"
    id: str


class PoolInfo(APIModel):
    id: str
    title: str = ""
    default_limit: int = 1
    limit: int = 1
    used: int = 0


class PhaseKey(APIModel):
    user_id: str | None = None
    scope: ScopeModel | None = None
    class_id: str | None = None
    course_id: str | None = None
    phase: str


class ClassSummary(APIModel):
    class_id: str = ""
    title: str = ""
    course_id: str | None = ""


class PoolStatus(PoolInfo):
    pass


class StepDetail(APIModel):
    id: str
    state: TaskState = TaskState.PENDING
    error: str | None = None
    quota: dict[str, int] = Field(default_factory=dict)
    reads: list[FileSpec] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class StepGroupDetail(APIModel):
    id: str
    state: TaskState = TaskState.PENDING
    depends_on: list[str] = Field(default_factory=list)
    steps: list[StepDetail] = Field(default_factory=list)


class PhaseDetail(APIModel):
    user_id: str = ""
    scope: ScopeModel | None = None
    class_id: str | None = None
    course_id: str | None = None
    phase: str
    state: TaskState = TaskState.PENDING
    depends_on: list[Any] = Field(default_factory=list)
    groups: list[StepGroupDetail] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class SchedulerState(APIModel):
    pools: list[PoolInfo] = Field(default_factory=list)
    phase_order: list[PhaseKey] = Field(default_factory=list)
    phases: list[PhaseDetail] = Field(default_factory=list)


class BootstrapResponse(APIModel):
    plugins: list[str] = Field(default_factory=list)
    classes: list[ClassSummary] = Field(default_factory=list)
    scheduler: SchedulerState = Field(default_factory=SchedulerState)
    user: UserInfo | None = None
    credits: CreditBalances | None = None


class ReorderPhasesRequest(APIModel):
    order: list[PhaseKey]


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
    title: str
    source: str
    kind: Literal["live", "recording"] = "recording"
    auto_note: bool = True
    course_id: str = ""


class SemesterReviewRequest(APIModel):
    instruction: str | None = None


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
    instruction: str | None = None


class NoteStepOutputResponse(APIModel):
    step_id: str
    label: str
    state: str
    available: bool = False
    is_draft: bool = False
    summary: str = ""
    files: list[str] = Field(default_factory=list)
    markdown: str = ""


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
    secret: bool = False
    visible_when: SettingVisibility | None = None


class SettingsGroup(APIModel):
    name: str
    items: list[SettingItem] = Field(default_factory=list)


class SettingsResponse(APIModel):
    groups: list[SettingsGroup] = Field(default_factory=list)
    values: dict[str, Any] = Field(default_factory=dict)


class SettingsUpdateRequest(APIModel):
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
    topic: str
    level: str = ""
    evidence: str = ""


class PreferenceCreateRequest(APIModel):
    scope: Literal["ask", "notes"]
    text: str


class PreferenceResolveRequest(APIModel):
    accept: bool


class ExecutionBlock(APIModel):
    id: str
    kind: str
    status: str
    text: str | None = None
    name: str | None = None
    arguments: Any = None
    result: Any = None
    seconds: float | None = None


class ExecutionAgent(APIModel):
    id: str
    name: str
    role: str
    blocks: list[ExecutionBlock] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)


class AgentLogResponse(APIModel):
    step_id: str
    state: str
    agent_session_id: str | None
    can_message: bool
    agents: dict[str, ExecutionAgent] = Field(default_factory=dict)


class AgentMessageRequest(APIModel):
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
    ]
    payload: dict[str, Any] = Field(default_factory=dict)
