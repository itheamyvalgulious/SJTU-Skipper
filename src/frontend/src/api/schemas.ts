import type { ModelsConfig } from "@oh-my-pi/pi-coding-agent/config/models-config-schema";
import type { CalendarDate } from "../core/calendarDate";

export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };
export type JsonObject = { [key: string]: JsonValue };
export type TaskState = "pending" | "running" | "completed";

export interface ScopeInfo {
  kind: "class" | "course";
  id: string;
}

export interface FileSpec {
  scope?: ScopeInfo | null;
  phase: string;
  path: string;
}

export type SettingType =
  | "string"
  | "text"
  | "int"
  | "float"
  | "bool"
  | "select"
  | "json"
  | "action";

export interface UserInfo {
  id: string;
  canvas_user_id: string;
  login_id: string;
  display_name: string;
  auth_mode?: "canvas" | "email";
  roles: string[];
}

export interface EmailCodeResponse {
  ok: boolean;
  email: string;
  expires_in: number;
  cooldown: number;
}

export interface CreditBalances {
  stt: number;
  llm: number;
}

export interface AuthSessionResponse {
  ok: boolean;
  user: UserInfo;
  permissions: string[];
  credits: CreditBalances | null;
}

export interface PoolInfo {
  id: string;
  title: string;
  default_limit: number;
  limit: number;
  used: number;
}

export type PoolStatus = PoolInfo;

export interface PhaseKey {
  user_id: string;
  scope: ScopeInfo;
  class_id?: string | null;
  course_id?: string | null;
  phase: string;
}

export interface ProgressValue {
  completed: number;
  total?: number | null;
  unit?: string;
}

export type SchedulerProgress = PhaseKey & {
  progress: ProgressValue;
} & (
    | { target: "step"; group_id: string; step_id: string }
    | { target: "phase"; name: string }
    | { target: "initialization" }
  );

type RecognitionResult = "text" | "empty" | "failed" | "skipped";

export interface StepMetadata {
  result_status?: RecognitionResult;
  skipped?: boolean;
  start?: number;
  end?: number | null;
  progress?: ProgressValue;
  agent?: boolean;
  type?: string;
  title?: string;
  detail?: string;
}

export interface PhaseMetadata {
  recognition?: Partial<Record<"stt" | "vlm", Partial<Record<RecognitionResult, number>>>>;
  title?: string;
  mode?: "live" | "recording";
  cancelled?: boolean;
  failed?: boolean;
  prepared?: boolean;
  error?: string;
  services?: string[];
  chunks_enabled?: boolean;
  visual_only?: boolean;
  visual_only_reason?: string;
  course_name?: string;
  start_date?: CalendarDate | null;
  end_date?: CalendarDate | null;
  initialization?: { state: TaskState; stage?: string; progress?: ProgressValue; error?: string };
  progress?: Record<string, ProgressValue>;
}

export interface ClassSummary {
  class_id: string;
  title: string;
  course_id?: string;
}

export interface CourseSummary {
  course_id: string;
  name: string;
}

export interface StepDetail {
  id: string;
  state: TaskState;
  error: string | null;
  quota: Record<string, number>;
  reads: FileSpec[];
  writes: string[];
  meta: StepMetadata;
}

export interface StepGroupDetail {
  id: string;
  state: TaskState;
  depends_on: string[];
  steps: StepDetail[];
}

export interface PhaseDetail extends PhaseKey {
  class_id: string | null;
  state: TaskState;
  depends_on: { key: PhaseKey; mode: "hard" | "await" }[];
  groups: StepGroupDetail[];
  meta: PhaseMetadata;
}

export interface SchedulerState {
  pools: PoolInfo[];
  phase_order: PhaseKey[];
  phases: PhaseDetail[];
}

export interface BootstrapResponse {
  plugins: string[];
  classes: ClassSummary[];
  courses?: CourseSummary[];
  scheduler: SchedulerState;
  user: UserInfo;
  permissions: string[];
  credits?: CreditBalances | null;
}

export interface ReorderPhasesRequest {
  order: Pick<PhaseKey, "scope" | "phase">[];
}

export interface ClassSource {
  id: string;
  kind: "live" | "recording";
  course: string;
  name: string;
  label: string;
  videos: string[];
  live_id: string | null;
}
export interface CourseAction {
  action: "input.open_class";
  value: ClassSource;
}
export interface CourseClassNode {
  id: string;
  label: string;
  subtitle: string;
  action: CourseAction;
  live: boolean;
}
export interface CourseNode {
  id: string;
  course_id: string;
  loaded: boolean;
  label: string;
  deletable?: boolean;
  children: CourseClassNode[];
  subtitle?: string;
  live?: boolean;
}
export interface CourseTreeResponse {
  classes: ClassSummary[];
  tree: CourseNode[];
  errors: string[];
}

export interface StartClassRequest {
  auto_note: boolean;
}

export interface ManualSourceRequest {
  title: string;
  source: string;
  kind: "live" | "recording";
  auto_note: boolean;
  course_id?: string;
}

export interface CourseMaterialItem {
  id: string;
  name?: string;
  filename: string;
  size_bytes?: number;
  size?: number;
  char_count?: number;
  sha256?: string;
  kind?: string;
  pages?: number | null;
  source?: string;
  canvas_file_id?: number;
  canvas_path?: string;
  canvas_updated_at?: string;
  created_at?: number;
  uploaded_at?: number;
}

export interface CourseMaterialsResponse {
  course_id: string;
  materials: CourseMaterialItem[];
}

export interface SemesterClassSummary {
  class_id: string;
  title: string;
  date?: CalendarDate | null;
}

export interface SemesterReviewStatusResponse {
  course_id: string;
  course_name?: string;
  has_published: boolean;
  phase: PhaseDetail | null;
  materials: CourseMaterialItem[];
  classes?: SemesterClassSummary[];
  canvas_sync_available?: boolean;
}

export interface CanvasSyncMaterialsResponse {
  ok: boolean;
  available?: boolean;
  imported: number;
  skipped: number;
  failed: number;
  materials: CourseMaterialItem[];
  errors?: string[];
}

export interface DocumentVideoRange {
  video_number: number;
  start: number;
  end: number;
}

export interface DocEntry {
  key: string;
  title: string;
  path: string;
  phase: string;
  source_kind: "published" | "chunk" | "draft";
  step_id: string | null;
  start: number | null;
  end: number | null;
  video_ranges: DocumentVideoRange[];
}
export interface ClassDocumentsResponse {
  published: DocEntry[];
  chunks: DocEntry[];
  drafts: DocEntry[];
  visual_only?: boolean;
  visual_only_reason?: string;
}

export interface DocumentContentResponse {
  markdown: string;
  graph_versions: Record<string, string>;
  qa_items: QaItem[];
  readonly: boolean;
}

export interface QaItem {
  id: string;
  parent_qa_id?: string | null;
  target_path: string;
  anchor_quote: string;
  before: string;
  after: string;
  question: string;
  answer: string;
  intensity: "instant" | "research";
  status: "pending" | "done" | "error";
  collapsed: boolean;
  activity?: { message?: string };
}

export interface NoteGenerateRequest {
  instruction?: string | null;
}

export interface AskRequest {
  question: string;
  parent_qa_id: string | null;
  target_path: string;
  anchor_quote: string;
  before: string;
  after: string;
  intensity: "instant" | "research";
}

export interface CollapseRequest {
  collapsed: boolean;
}

export interface TranscriptSegment {
  start: number;
  end: number;
  text: string;
}
export interface BoardEntry extends TranscriptSegment {
  image_path: string | null;
  phase?: string;
  step_id?: string;
}
export interface SttFeedResponse {
  class_id: string;
  entries: TranscriptSegment[];
  items: TranscriptSegment[];
}

export interface VlmFeedResponse {
  class_id: string;
  entries: BoardEntry[];
  items: BoardEntry[];
}

export interface SettingOption {
  value: JsonPrimitive;
  label: string;
}

export interface SettingDefinition {
  key: string;
  label: string;
  type: SettingType;
  default: JsonValue;
  nullable: boolean;
  group: string;
  section: string;
  description: string;
  options: SettingOption[];
  order: number;
  placeholder: string;
  hidden: boolean;
  readonly: boolean;
  visible_when?: { key: string; values: JsonValue[] } | null;
}

export interface SettingsGroup {
  name: string;
  items: SettingDefinition[];
}

export interface SettingsResponse {
  groups: SettingsGroup[];
  values: Record<string, JsonValue>;
}

export interface SettingsUpdateRequest {
  values: Record<string, JsonValue>;
}

export interface JsonSchema {
  $ref?: string;
  $defs?: Record<string, JsonSchema>;
  definitions?: Record<string, JsonSchema>;
  type?: string | string[] | undefined;
  title?: string;
  description?: string;
  properties?: Record<string, JsonSchema>;
  required?: string[] | undefined;
  additionalProperties?: boolean | JsonSchema;
  items?: JsonSchema;
  anyOf?: JsonSchema[];
  oneOf?: JsonSchema[];
  enum?: JsonPrimitive[];
  const?: JsonPrimitive;
  default?: JsonValue;
  nullable?: boolean;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  multipleOf?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  minItems?: number;
  maxItems?: number;
  format?: string;
}

type ProviderDefinition = NonNullable<ModelsConfig["providers"]>[string];
export type LlmProviderDefinition = ProviderDefinition & { models: ModelDef[] };
export type LlmModelsDefinition = Omit<ModelsConfig, "providers"> & {
  providers: Record<string, LlmProviderDefinition>;
};

export interface LlmConfigurationRequest {
  models: LlmModelsDefinition;
  roles: Record<string, string>;
}

export type ModelDef = NonNullable<ProviderDefinition["models"]>[number];

export interface LlmProvider {
  id: string;
  baseUrl: string;
  api: string;
  auth: "apiKey" | "oauth" | "none";
  configured: boolean;
  source: string;
  models: ModelDef[];
}

export interface LlmRoleDefinition {
  default_selector?: string;
  id: string;
  title: string;
  input: ("text" | "image")[];
}

export interface LlmLoginState {
  provider: string;
  uri: string;
  code: string;
  valid_for: number;
}

export interface LlmLoginResponse {
  ok: boolean;
  message: string;
  login: LlmLoginState | null;
  login_status: string;
}

export interface LlmCatalogResponse {
  providers: LlmProvider[];
  role_definitions: LlmRoleDefinition[];
  selectors: Record<string, string>;
  roles: Record<string, { provider: string; model: string; thinkingLevel?: string }>;
  role_errors: Record<string, { selector: string; error: string }>;
  definitions: LlmConfigurationRequest;
  definition_schema: JsonSchema;
  login: LlmLoginState | null;
  login_status: string;
}

export interface ProviderSaveRequest {
  id: string;
  base_url: string;
  api: string;
  auth: LlmProvider["auth"];
  models?: ModelDef[];
}

export interface LearningUpsertRequest {
  topic: string;
  level: string;
  evidence: string;
}

export type PreferenceScope = "ask" | "notes";

export interface PreferenceCreateRequest {
  scope: PreferenceScope;
  text: string;
}

export interface PreferenceValue {
  text: string;
  scopes: PreferenceScope[];
}

export interface PreferenceItem extends PreferenceValue {
  id: string;
}

export interface PreferenceSuggestion {
  id: string;
  before: PreferenceValue | null;
  after: PreferenceValue | null;
}

export interface PreferencesResponse {
  confirmed: PreferenceItem[];
  pending: PreferenceSuggestion[];
}

export interface ExecutionBlock {
  id?: string;
  scene_id?: string | null;
  label?: string;
  plain?: boolean;
  kind: string;
  status?: string;
  text?: string;
  content?: string;
  tool_name?: string;
  name?: string;
  arguments?: JsonValue;
  result?: JsonValue;
  seconds?: number | null;
  error?: string | null;
  report?: JsonValue;
}
export interface ExecutionMetrics {
  model?: string | null;
  thinking?: string | null;
  context_tokens?: number | null;
  context_window?: number | null;
  llm_seconds?: number | null;
  tool_seconds?: number | null;
  output_tokens?: number | null;
  tokens_per_second?: number | null;
}

export interface ExecutionAgent {
  id: string;
  name: string;
  role: string;
  can_message: boolean;
  blocks: ExecutionBlock[];
  metrics: ExecutionMetrics;
}
export interface AgentLogSession {
  session_id: string;
  scope_kind?: ScopeInfo["kind"];
  class_id: string;
  phase: string;
  step_id: string;
}
export interface AgentLogResponse {
  state: string;
  agents: Record<string, ExecutionAgent>;
}

export interface AgentMessageRequest {
  agent_id: string;
  message: string;
}

export type WsEventType =
  | "access.updated"
  | "scheduler.updated"
  | "scheduler.progress"
  | "agent.log.updated"
  | "manim.log.updated"
  | "reader.updated"
  | "stt.updated"
  | "vlm.updated"
  | "settings.updated"
  | "quota.updated"
  | "toast";

interface ViewEventPayload {
  run_id?: string;
  session_id?: string;
  sessions_changed?: boolean;
  class_id?: string;
  course_id?: string;
  scope_kind?: "class" | "course";
  phase?: string;
  step_id?: string;
}
export type WsEvent =
  | { type: "scheduler.updated"; payload: SchedulerState & ViewEventPayload }
  | { type: "scheduler.progress"; payload: SchedulerProgress & ViewEventPayload }
  | { type: "quota.updated"; payload: { credits: CreditBalances } & ViewEventPayload }
  | { type: "toast"; payload: ViewEventPayload & { message: string; level?: "info" | "error" } }
  | {
      type: Exclude<
        WsEventType,
        "scheduler.updated" | "scheduler.progress" | "quota.updated" | "toast"
      >;
      payload: ViewEventPayload;
    };
