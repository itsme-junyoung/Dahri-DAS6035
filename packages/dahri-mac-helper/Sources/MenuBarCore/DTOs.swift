import Foundation

// MARK: - Wire DTOs (Sendable, §7.1 / §7.2 Contract)

public struct DaemonSession: Equatable, Sendable {
    public let host: String
    public let port: Int
    public let token: String

    public init(host: String, port: Int, token: String) {
        self.host = host
        self.port = port
        self.token = token
    }
}

public struct DahriSessionFile: Decodable, Sendable {
    public let token: String
    public let host: String?
    public let port: Int?

    public init(token: String, host: String? = nil, port: Int? = nil) {
        self.token = token
        self.host = host
        self.port = port
    }
}

struct NonceResponse: Decodable, Sendable {
    let nonce: String
}

public struct ApiErrorDetailsDTO: Decodable, Sendable {
    public let subcode: String?

    public init(subcode: String? = nil) {
        self.subcode = subcode
    }
}

public struct ApiErrorPayloadDTO: Decodable, Sendable {
    public let code: String?
    public let message: String?
    public let fix_hint: String?
    public let details: ApiErrorDetailsDTO?

    private enum CodingKeys: String, CodingKey {
        case code
        case message
        case fix_hint
        case details
    }

    public init(
        code: String? = nil,
        message: String? = nil,
        fix_hint: String? = nil,
        details: ApiErrorDetailsDTO? = nil
    ) {
        self.code = code
        self.message = message
        self.fix_hint = fix_hint
        self.details = details
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.code = try? c.decodeIfPresent(String.self, forKey: .code)
        self.message = try? c.decodeIfPresent(String.self, forKey: .message)
        self.fix_hint = try? c.decodeIfPresent(String.self, forKey: .fix_hint)
        self.details = try? c.decodeIfPresent(ApiErrorDetailsDTO.self, forKey: .details)
    }
}

public struct ApiErrorDTO: Decodable, Sendable {
    public let error: ApiErrorPayloadDTO?
    public let code: String?
    public let message: String?
    public let fix_hint: String?
    public let details: ApiErrorDetailsDTO?

    private enum CodingKeys: String, CodingKey {
        case error
        case code
        case message
        case fix_hint
        case details
    }

    public init(
        error: ApiErrorPayloadDTO? = nil,
        code: String? = nil,
        message: String? = nil,
        fix_hint: String? = nil,
        details: ApiErrorDetailsDTO? = nil
    ) {
        self.error = error
        self.code = code
        self.message = message
        self.fix_hint = fix_hint
        self.details = details
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.error = try? c.decodeIfPresent(ApiErrorPayloadDTO.self, forKey: .error)
        self.code = try? c.decodeIfPresent(String.self, forKey: .code)
        self.message = try? c.decodeIfPresent(String.self, forKey: .message)
        self.fix_hint = try? c.decodeIfPresent(String.self, forKey: .fix_hint)
        self.details = try? c.decodeIfPresent(ApiErrorDetailsDTO.self, forKey: .details)
    }

    public var resolvedCode: String {
        error?.code ?? code ?? "E_INTERNAL"
    }

    public var resolvedSubcode: String? {
        error?.details?.subcode ?? details?.subcode
    }

    public var resolvedMessage: String? {
        error?.message ?? message
    }
}

public struct HealthDTO: Decodable, Sendable {
    public let status: String
    public let active_profile: String
    public let active_model: String?
    public let configured_profile: String?
    public let selection_source: String?
    public let recommended_model: String?
    public let recommendation_reason: String?
    public let inference_deferred: Bool?
    public let omlx_ok: Bool?
    public let ollama_ok: Bool?
    public let models_loaded: [String]?
    public let ttft_ms: Int?
    public let vector_enabled: Bool?
    public let chat_model_ready: Bool?
    public let embed_model_ready: Bool?
    public let missing_models: [String]?
    public let debug_level: String?

    public init(
        status: String = "ok",
        active_profile: String = "default",
        active_model: String? = nil,
        configured_profile: String? = nil,
        selection_source: String? = nil,
        recommended_model: String? = nil,
        recommendation_reason: String? = nil,
        inference_deferred: Bool? = nil,
        omlx_ok: Bool? = nil,
        ollama_ok: Bool? = true,
        models_loaded: [String]? = nil,
        ttft_ms: Int? = nil,
        vector_enabled: Bool? = nil,
        chat_model_ready: Bool? = true,
        embed_model_ready: Bool? = true,
        missing_models: [String]? = nil,
        debug_level: String? = nil
    ) {
        self.status = status
        self.active_profile = active_profile
        self.active_model = active_model
        self.configured_profile = configured_profile
        self.selection_source = selection_source
        self.recommended_model = recommended_model
        self.recommendation_reason = recommendation_reason
        self.inference_deferred = inference_deferred
        self.omlx_ok = omlx_ok
        self.ollama_ok = ollama_ok
        self.models_loaded = models_loaded
        self.ttft_ms = ttft_ms
        self.vector_enabled = vector_enabled
        self.chat_model_ready = chat_model_ready
        self.embed_model_ready = embed_model_ready
        self.missing_models = missing_models
        self.debug_level = debug_level
    }
}

struct DebugLevelBody: Encodable, Sendable {
    let level: String
}

struct DebugLevelResponseDTO: Decodable, Sendable {
    let level: String
}

public struct ProfileItemDTO: Decodable, Sendable, Identifiable, Hashable {
    public var id: String { profile_id }
    public let profile_id: String
    public let backend: String?
    public let base_url: String?
    public let chat_model: String
    public let vlm_model: String?
    public let num_ctx: Int?
    public let keep_alive: String?
    public let backend_ready: Bool?
    public let reachable: Bool?

    public init(
        profile_id: String,
        backend: String? = nil,
        base_url: String? = nil,
        chat_model: String,
        vlm_model: String? = nil,
        num_ctx: Int? = nil,
        keep_alive: String? = nil,
        backend_ready: Bool? = nil,
        reachable: Bool? = nil
    ) {
        self.profile_id = profile_id
        self.backend = backend
        self.base_url = base_url
        self.chat_model = chat_model
        self.vlm_model = vlm_model
        self.num_ctx = num_ctx
        self.keep_alive = keep_alive
        self.backend_ready = backend_ready
        self.reachable = reachable
    }
}

public struct ProfilesResponseDTO: Decodable, Sendable {
    public let configured_profile: String?
    public let active_profile: String
    public let backend_ready: Bool?
    public let active_spec: ProfileItemDTO?
    public let profiles: [ProfileItemDTO]

    public init(
        configured_profile: String? = nil,
        active_profile: String,
        backend_ready: Bool? = nil,
        active_spec: ProfileItemDTO? = nil,
        profiles: [ProfileItemDTO] = []
    ) {
        self.configured_profile = configured_profile
        self.active_profile = active_profile
        self.backend_ready = backend_ready
        self.active_spec = active_spec
        self.profiles = profiles
    }
}

struct ProfileSelectBody: Encodable, Sendable {
    let profile_id: String
}

public struct ProfileSelectResponse: Decodable, Sendable {
    public let configured_profile: String?
    public let active_profile: String?
    public let backend_ready: Bool?
    public let active_spec: ProfileItemDTO

    public init(
        configured_profile: String? = nil,
        active_profile: String? = nil,
        backend_ready: Bool? = nil,
        active_spec: ProfileItemDTO
    ) {
        self.configured_profile = configured_profile
        self.active_profile = active_profile
        self.backend_ready = backend_ready
        self.active_spec = active_spec
    }
}

public struct ScanResponseDTO: Decodable, Sendable {
    public let run_id: String?
    public let batch_id: String?
    public let plan_id: String?
    public let status: String?
    public let queued_count: Int?
    public let indexed_count: Int?
    public let pending_count: Int?
    public let missing_roots: [String]?

    public init(
        run_id: String? = nil,
        batch_id: String? = nil,
        plan_id: String? = nil,
        status: String? = nil,
        queued_count: Int? = nil,
        indexed_count: Int? = nil,
        pending_count: Int? = nil,
        missing_roots: [String]? = nil
    ) {
        self.run_id = run_id
        self.batch_id = batch_id
        self.plan_id = plan_id
        self.status = status
        self.queued_count = queued_count
        self.indexed_count = indexed_count
        self.pending_count = pending_count
        self.missing_roots = missing_roots
    }

    public var feedback: InlineFeedback {
        let pending = pending_count ?? 0
        if status == "INDEXED_ONLY" {
            let indexed = indexed_count ?? 0
            let missing = missing_roots?.count ?? 0
            return InlineFeedback(
                tone: .pending,
                title: indexed > 0 ? "파일 \(indexed)개를 검색할 수 있어요" : "검색에 추가된 파일이 없어요",
                detail: "모델을 사용할 수 없어 새 제안은 없어요."
                    + (pending > 0 ? " 파일 \(pending)개는 이미 검토 중이에요." : "")
                    + (missing > 0 ? " 폴더 \(missing)곳을 찾지 못했어요." : ""),
                actionLabel: pending > 0 ? "검토하기" : nil,
                actionNextPath: pending > 0 ? "/inbox" : nil
            )
        }
        let count = queued_count ?? 0
        if count > 0 {
            return InlineFeedback(
                tone: .safe,
                title: "새 파일 \(count)개를 찾았어요",
                detail: "아래 정리할 파일 목록에 바로 반영했어요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        } else if let missing = missing_roots, !missing.isEmpty {
            return InlineFeedback(
                tone: .pending,
                title: "일부 정리할 폴더를 찾지 못했어요",
                detail: "없는 폴더 경로가 있어요. 폴더 · 보호 설정에서 정리할 폴더를 확인해 주세요.",
                actionLabel: "폴더 · 보호 설정",
                actionNextPath: "/ledger?tab=governance"
            )
        } else if pending > 0 {
            return InlineFeedback(
                tone: .safe,
                title: "파일 \(pending)개는 이미 검토 중이에요",
                detail: "기존 제안에서 확인해 주세요.",
                actionLabel: "검토하기",
                actionNextPath: "/inbox"
            )
        } else {
            return InlineFeedback(
                tone: .safe,
                title: "새로 정리할 파일이 없어요",
                detail: "지정한 폴더에 새로 생긴 스크린샷이나 문서가 아직 없어요.",
                actionLabel: nil,
                actionNextPath: nil
            )
        }
    }
}

public struct InboxFileMetaDTO: Decodable, Sendable {
    public let file_id: String
    public let basename_nfc: String
    public let ext: String
    public let size_bytes: Int
    public let perception_tier: Int?
    public let contains_pii: Bool
    public let is_dataless: Bool?
    public let is_image: Bool?
    public let preview_available: Bool?
    public let preview_url: String?
    public let safe_excerpt: String?
    public let decision_source_ko: String?
    public let ttl_expires_at: String?
    public let ttl_expired: Bool?
    public let burst_group_size: Int?

    public init(
        file_id: String,
        basename_nfc: String,
        ext: String = "txt",
        size_bytes: Int = 0,
        perception_tier: Int? = nil,
        contains_pii: Bool = false,
        is_dataless: Bool? = nil,
        is_image: Bool? = nil,
        preview_available: Bool? = nil,
        preview_url: String? = nil,
        safe_excerpt: String? = nil,
        decision_source_ko: String? = nil,
        ttl_expires_at: String? = nil,
        ttl_expired: Bool? = nil,
        burst_group_size: Int? = nil
    ) {
        self.file_id = file_id
        self.basename_nfc = basename_nfc
        self.ext = ext
        self.size_bytes = size_bytes
        self.perception_tier = perception_tier
        self.contains_pii = contains_pii
        self.is_dataless = is_dataless
        self.is_image = is_image
        self.preview_available = preview_available
        self.preview_url = preview_url
        self.safe_excerpt = safe_excerpt
        self.decision_source_ko = decision_source_ko
        self.ttl_expires_at = ttl_expires_at
        self.ttl_expired = ttl_expired
        self.burst_group_size = burst_group_size
    }
}

public struct AmbiguityQuestionDTO: Decodable, Sendable {
    public let question_id: String
    public let file_id: String?
    public let prompt_ko: String
    public let options: [String]
    public let reason_code: String

    public init(
        question_id: String,
        file_id: String? = nil,
        prompt_ko: String,
        options: [String] = [],
        reason_code: String = "MULTI_PROJECT"
    ) {
        self.question_id = question_id
        self.file_id = file_id
        self.prompt_ko = prompt_ko
        self.options = options
        self.reason_code = reason_code
    }
}

public struct ProposedActionDTO: Decodable, Sendable {
    public let action_id: String
    public let op: String
    public let entry_kind: String?
    public let source_file_id: String?
    public let source_path: String
    public let destination_root_id: String?
    public let relative_subpath: String?
    public let new_basename: String?
    public let finder_tags: [String]?
    public let evidence_summary: String?
    public let rule_match_id: String?

    public init(
        action_id: String,
        op: String,
        entry_kind: String? = nil,
        source_file_id: String? = nil,
        source_path: String,
        destination_root_id: String? = nil,
        relative_subpath: String? = nil,
        new_basename: String? = nil,
        finder_tags: [String]? = nil,
        evidence_summary: String? = nil,
        rule_match_id: String? = nil
    ) {
        self.action_id = action_id
        self.op = op
        self.entry_kind = entry_kind
        self.source_file_id = source_file_id
        self.source_path = source_path
        self.destination_root_id = destination_root_id
        self.relative_subpath = relative_subpath
        self.new_basename = new_basename
        self.finder_tags = finder_tags
        self.evidence_summary = evidence_summary
        self.rule_match_id = rule_match_id
    }
}

public struct ActionBatchPlanDTO: Decodable, Sendable {
    public let plan_id: String
    public let policy_version: String?
    public let routing_pattern: String?
    public let autonomy_tier_requested: String?
    public let ambiguity_question: AmbiguityQuestionDTO?
    public let actions: [ProposedActionDTO]

    public init(
        plan_id: String,
        policy_version: String? = nil,
        routing_pattern: String? = nil,
        autonomy_tier_requested: String? = nil,
        ambiguity_question: AmbiguityQuestionDTO? = nil,
        actions: [ProposedActionDTO] = []
    ) {
        self.plan_id = plan_id
        self.policy_version = policy_version
        self.routing_pattern = routing_pattern
        self.autonomy_tier_requested = autonomy_tier_requested
        self.ambiguity_question = ambiguity_question
        self.actions = actions
    }
}

public struct PrecheckItemDTO: Decodable, Sendable {
    public let check_id: String
    public let passed: Bool
    public let detail_ko: String

    public init(check_id: String, passed: Bool, detail_ko: String = "") {
        self.check_id = check_id
        self.passed = passed
        self.detail_ko = detail_ko
    }
}

public struct PolicyVerdictDTO: Decodable, Sendable {
    public let plan_id: String?
    public let decision: String
    public let effective_autonomy_tier: String
    public let additional_confirmation_required: Bool
    public let prechecks: [PrecheckItemDTO]
    public let denial_codes: [String]?

    public init(
        plan_id: String? = nil,
        decision: String = "REQUIRE_APPROVAL",
        effective_autonomy_tier: String = "L2",
        additional_confirmation_required: Bool = false,
        prechecks: [PrecheckItemDTO] = [],
        denial_codes: [String]? = nil
    ) {
        self.plan_id = plan_id
        self.decision = decision
        self.effective_autonomy_tier = effective_autonomy_tier
        self.additional_confirmation_required = additional_confirmation_required
        self.prechecks = prechecks
        self.denial_codes = denial_codes
    }
}

public struct InboxItemDTO: Decodable, Sendable, Identifiable {
    public var id: String { plan_id }
    public let batch_id: String
    public let plan_id: String
    public let run_id: String?
    public let status: String
    public let autonomy_tier: String?
    public let created_at: String?
    public let is_sandbox: Bool?
    public let plan: ActionBatchPlanDTO
    public let verdict: PolicyVerdictDTO
    public let file_previews: [String: InboxFileMetaDTO]?

    public init(
        batch_id: String,
        plan_id: String,
        run_id: String? = nil,
        status: String = "AWAITING_APPROVAL",
        autonomy_tier: String? = nil,
        created_at: String? = nil,
        is_sandbox: Bool? = nil,
        plan: ActionBatchPlanDTO,
        verdict: PolicyVerdictDTO,
        file_previews: [String: InboxFileMetaDTO]? = nil
    ) {
        self.batch_id = batch_id
        self.plan_id = plan_id
        self.run_id = run_id
        self.status = status
        self.autonomy_tier = autonomy_tier
        self.created_at = created_at
        self.is_sandbox = is_sandbox
        self.plan = plan
        self.verdict = verdict
        self.file_previews = file_previews
    }

    /// Checks BOTH `file_previews` `contains_pii` AND `NO_PII_RISK` precheck failure.
    public var hasPii: Bool {
        let previewFlagged = file_previews?.values.contains(where: { $0.contains_pii }) == true
        let precheckFailed = verdict.prechecks.contains(where: { $0.check_id == "NO_PII_RISK" && !$0.passed })
        return previewFlagged || precheckFailed
    }

    /// Frozen §7.2 Safe-Only 1-Click Approve Predicate.
    public var canOneClickApprove: Bool {
        (verdict.decision == "REQUIRE_APPROVAL" || verdict.decision == "ALLOW_AUTO")
            && !plan.actions.isEmpty && plan.actions.allSatisfy { $0.op == "write_tags" }
            && plan.ambiguity_question == nil
            && verdict.effective_autonomy_tier != "L3"
            && !verdict.additional_confirmation_required
            && !hasPii
    }

    private var primaryAction: ProposedActionDTO? {
        plan.actions.first
    }

    private var primaryFileMeta: InboxFileMetaDTO? {
        if let fid = primaryAction?.source_file_id, let meta = file_previews?[fid] {
            return meta
        }
        return file_previews?.values.first
    }

    public var primaryBasename: String {
        if let metaName = primaryFileMeta?.basename_nfc, !metaName.isEmpty {
            return metaName
        }
        if let src = primaryAction?.source_path, !src.isEmpty {
            return URL(fileURLWithPath: src).lastPathComponent
        }
        return plan_id
    }

    public var isImageFile: Bool {
        if let isImg = primaryFileMeta?.is_image {
            return isImg
        }
        let ext = URL(fileURLWithPath: primaryBasename).pathExtension.lowercased()
        return ["png", "jpg", "jpeg", "webp", "gif"].contains(ext)
    }

    public var destinationSummaryKo: String {
        guard let action = primaryAction else {
            return "정리 내용 확인 필요"
        }
        if action.op == "write_tags" {
            return "태그만 붙이기"
        }
        if action.op == "rename" {
            if let newName = action.new_basename, !newName.isEmpty {
                return "이름만 다듬기 → \(newName)"
            }
            return "이름만 다듬기"
        }
        if action.op == "quarantine_move" {
            return "복원 대기함으로 이동"
        }
        let destLabel = Self.canonicalDestLabel(action.destination_root_id)
        if let destLabel, !destLabel.isEmpty {
            if let sub = action.relative_subpath, !sub.isEmpty {
                return "\(destLabel) / \(sub)"
            }
            return destLabel
        }
        if let sub = action.relative_subpath, !sub.isEmpty {
            return sub
        }
        if let newName = action.new_basename, !newName.isEmpty, newName != primaryBasename {
            return "이름 바꾸기 → \(newName)"
        }
        return "폴더 정리 추천"
    }

    public var previewTags: [String] {
        Array((primaryAction?.finder_tags ?? []).prefix(2))
    }

    public var guardedBadgeLabel: String? {
        if verdict.decision == "DENY" {
            return "안전 기준 제한"
        }
        if hasPii {
            return "개인정보 확인"
        }
        if plan.ambiguity_question != nil {
            return "폴더 선택 필요"
        }
        if verdict.effective_autonomy_tier == "L3" || verdict.additional_confirmation_required {
            return "추가 확인 필요"
        }
        return nil
    }

    private static func canonicalDestLabel(_ destId: String?) -> String? {
        guard let destId else { return nil }
        switch destId {
        case "courses": return "강의·과제"
        case "dev_errors": return "개발·오류"
        case "receipts_admin": return "영수증·행정"
        case "papers_ref": return "논문·참고"
        case "design_ui": return "디자인·UI"
        case "projects": return "프로젝트"
        case "archive": return "보관함"
        default: return destId
        }
    }
}

struct InboxDecideBody: Encodable, Sendable {
    let decision: String
    let edits: [String]
    let second_factor_checked: Bool
}

public struct LedgerEntryDTO: Decodable, Sendable {
    public let entry_id: String
    public let op_kind: String
    public let state: String
    public let pre_path: String
    public let intended_path: String?
    public let post_path: String?
    public let can_undo: Bool?
    public let undo_block_reason: String?

    public init(
        entry_id: String,
        op_kind: String = "write_tags",
        state: String = "VERIFIED",
        pre_path: String = "",
        intended_path: String? = nil,
        post_path: String? = nil,
        can_undo: Bool? = true,
        undo_block_reason: String? = nil
    ) {
        self.entry_id = entry_id
        self.op_kind = op_kind
        self.state = state
        self.pre_path = pre_path
        self.intended_path = intended_path
        self.post_path = post_path
        self.can_undo = can_undo
        self.undo_block_reason = undo_block_reason
    }
}

/// Both the Mac reading and a completed operation need a real, time-zoned timestamp.
public func parseDaemonTimestamp(_ timestamp: String?) -> Date? {
    guard let timestamp,
          timestamp.wholeMatch(of: /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})/) != nil
    else { return nil }
    let parser = DateFormatter()
    parser.locale = Locale(identifier: "en_US_POSIX")
    parser.dateFormat = timestamp.contains(".") ? "yyyy-MM-dd'T'HH:mm:ss.SSSXXXXX" : "yyyy-MM-dd'T'HH:mm:ssXXXXX"
    return parser.date(from: timestamp)
}

/// Decode only evidence for a menu summary. Titles and paths can contain private names.
public struct MenuTimelineDTO: Decodable, Sendable {
    struct Item: Decodable, Sendable {
        struct Entry: Decodable, Sendable { let state: String }
        let source: String
        let category: String
        let status: String
        let outcome: String?
        let is_sandbox: Bool
        let completed_at: String?
        let rolled_back_at: String?
        let item_count: Int
        let bytes_reclaimed: Int?
        let entries: [Entry]

        var confirmed: Bool {
            guard !is_sandbox, rolled_back_at == nil, item_count > 0 else { return false }
            let applied = ["applied", "trashed", "quarantined", "swapped"]
            if let outcome, !applied.contains(outcome) { return false }
            switch source {
            case "action_batches":
                return status == "VERIFIED" && entries.count == item_count && entries.allSatisfy { $0.state == "VERIFIED" }
            case "steward_cleanup_runs":
                // A successful vendor command can be a no-op. Require evidence of a change.
                return status == "succeeded" && (bytes_reclaimed ?? 0) > 0
            case "maintenance_audit_log":
                // A grouped audit can hide partial failures behind its first successful outcome.
                return item_count == 1 && status == outcome && applied.contains(status)
            default:
                // mac_care_items can substitute updated_at for a missing completion.
                return false
            }
        }
    }
    let items: [Item]
}

public struct LedgerBatchDTO: Decodable, Sendable, Identifiable {
    public var id: String { batch_id }
    public let batch_id: String
    public let plan_id: String?
    public let run_id: String?
    public let status: String
    public let autonomy_tier: String?
    public let created_at: String?
    public let committed_at: String?
    public let rolled_back_at: String?
    public let purged_at: String?
    public let can_undo: Bool?
    public let undo_block_reason: String?
    public let summary_title: String?
    public let trigger_kind: String?
    public let approved_by: String?
    public let planned_action_count: Int?
    public let is_sandbox: Bool?
    public let entries: [LedgerEntryDTO]?

    public init(
        batch_id: String,
        plan_id: String? = nil,
        run_id: String? = nil,
        status: String,
        autonomy_tier: String? = nil,
        created_at: String? = nil,
        committed_at: String? = nil,
        rolled_back_at: String? = nil,
        purged_at: String? = nil,
        can_undo: Bool? = nil,
        undo_block_reason: String? = nil,
        summary_title: String? = nil,
        trigger_kind: String? = nil,
        approved_by: String? = nil,
        planned_action_count: Int? = nil,
        is_sandbox: Bool? = nil,
        entries: [LedgerEntryDTO]? = nil
    ) {
        self.batch_id = batch_id
        self.plan_id = plan_id
        self.run_id = run_id
        self.status = status
        self.autonomy_tier = autonomy_tier
        self.created_at = created_at
        self.committed_at = committed_at
        self.rolled_back_at = rolled_back_at
        self.purged_at = purged_at
        self.can_undo = can_undo
        self.undo_block_reason = undo_block_reason
        self.summary_title = summary_title
        self.trigger_kind = trigger_kind
        self.approved_by = approved_by
        self.planned_action_count = planned_action_count
        self.is_sandbox = is_sandbox
        self.entries = entries
    }

    public var isUndoable: Bool {
        status == "VERIFIED" && purged_at == nil && rolled_back_at == nil && can_undo == true
    }

    public var displayTitle: String {
        if let title = summary_title?.trimmingCharacters(in: .whitespacesAndNewlines), !title.isEmpty {
            return title
        }
        return batch_id
    }

    public var fileCount: Int {
        if let count = entries?.count, count > 0 {
            return count
        }
        return planned_action_count ?? 0
    }

    public var shortTimestampKo: String? {
        guard let raw = committed_at ?? created_at, !raw.isEmpty else { return nil }
        let isoWithFrac = ISO8601DateFormatter()
        isoWithFrac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let isoPlain = ISO8601DateFormatter()
        isoPlain.formatOptions = [.withInternetDateTime]
        guard let date = isoWithFrac.date(from: raw) ?? isoPlain.date(from: raw) else { return nil }

        let fmt = DateFormatter()
        fmt.locale = Locale(identifier: "ko_KR")
        fmt.dateFormat = Calendar.current.isDateInToday(date) ? "HH:mm" : "M/d HH:mm"
        return fmt.string(from: date)
    }
}

public struct BatchUndoResultDTO: Decodable, Sendable {
    public let batch_id: String
    public let status: String
    public let restored_count: Int
    public let conflicts: [String]?

    public init(batch_id: String, status: String, restored_count: Int, conflicts: [String]? = nil) {
        self.batch_id = batch_id
        self.status = status
        self.restored_count = restored_count
        self.conflicts = conflicts
    }
}

public struct SmokeResult: Encodable, Sendable {
    public let app_bundle_ok: Bool
    public let daemon_ready: Bool
    public let nonce_minted: Bool
    public let steward_ok: Bool
    public let port: Int

    public init(
        app_bundle_ok: Bool,
        daemon_ready: Bool,
        nonce_minted: Bool,
        steward_ok: Bool,
        port: Int
    ) {
        self.app_bundle_ok = app_bundle_ok
        self.daemon_ready = daemon_ready
        self.nonce_minted = nonce_minted
        self.steward_ok = steward_ok
        self.port = port
    }
}

// MARK: - Steward & Conversation DTOs

public struct StewardStatusDTO: Decodable, Sendable, Equatable {
    public let enabled: Bool
    public let unread_insight_count: Int
    public let notifications_sent_today: Int
    public let daily_notification_cap: Int
    public let app_remnants_count: Int

    private enum CodingKeys: String, CodingKey {
        case enabled
        case unread_insight_count
        case notifications_sent_today
        case daily_notification_cap
        case app_remnants_count
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        enabled = try container.decode(Bool.self, forKey: .enabled)
        unread_insight_count = try container.decode(Int.self, forKey: .unread_insight_count)
        notifications_sent_today = try container.decode(Int.self, forKey: .notifications_sent_today)
        daily_notification_cap = try container.decode(Int.self, forKey: .daily_notification_cap)
        app_remnants_count = try container.decodeIfPresent(Int.self, forKey: .app_remnants_count) ?? 0
    }

    public init(
        enabled: Bool,
        unread_insight_count: Int,
        notifications_sent_today: Int,
        daily_notification_cap: Int,
        app_remnants_count: Int = 0
    ) {
        self.enabled = enabled
        self.unread_insight_count = unread_insight_count
        self.notifications_sent_today = notifications_sent_today
        self.daily_notification_cap = daily_notification_cap
        self.app_remnants_count = app_remnants_count
    }
}

public struct MaintenanceStatusSummaryDTO: Decodable, Sendable, Equatable {
    public let source: String?
    public let captured_at: String?
    public let memory_used_bytes: Int64?
    public let memory_total_bytes: Int64?
    public let memory_pressure: String?
    public let thermal_state: String?
    public let disk_free_bytes: Int64?
    public let disk_total_bytes: Int64?
    public let health_score: Int?
    public let bottleneck_level: String?
    public let bottleneck_summary_ko: String?
    public let causal_summary_ko: String?

    public init(
        health_score: Int? = nil,
        bottleneck_level: String? = nil,
        bottleneck_summary_ko: String? = nil,
        causal_summary_ko: String? = nil,
        source: String? = nil,
        captured_at: String? = nil,
        memory_used_bytes: Int64? = nil,
        memory_total_bytes: Int64? = nil,
        memory_pressure: String? = nil,
        thermal_state: String? = nil,
        disk_free_bytes: Int64? = nil,
        disk_total_bytes: Int64? = nil
    ) {
        self.source = source
        self.captured_at = captured_at
        self.memory_used_bytes = memory_used_bytes
        self.memory_total_bytes = memory_total_bytes
        self.memory_pressure = memory_pressure
        self.thermal_state = thermal_state
        self.disk_free_bytes = disk_free_bytes
        self.disk_total_bytes = disk_total_bytes
        self.health_score = health_score
        self.bottleneck_level = bottleneck_level
        self.bottleneck_summary_ko = bottleneck_summary_ko
        self.causal_summary_ko = causal_summary_ko
    }
}

public struct QuarantineStatusDTO: Decodable, Sendable, Equatable {
    public let batch_count: Int
    public let item_count: Int
    public let staged_bytes: Int64

    private enum CodingKeys: String, CodingKey {
        case batch_count
        case item_count
        case staged_bytes
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        batch_count = try container.decodeIfPresent(Int.self, forKey: .batch_count) ?? 0
        item_count = try container.decodeIfPresent(Int.self, forKey: .item_count) ?? 0
        staged_bytes = try container.decodeIfPresent(Int64.self, forKey: .staged_bytes) ?? 0
    }

    public init(
        batch_count: Int = 0,
        item_count: Int = 0,
        staged_bytes: Int64 = 0
    ) {
        self.batch_count = batch_count
        self.item_count = item_count
        self.staged_bytes = staged_bytes
    }
}

public struct StewardInsightDTO: Decodable, Sendable, Identifiable {
    public struct Payload: Decodable, Sendable {
        public let personal_topic: String?
        public let item_count: Int?
        public let item_keys: [String]

        public init(personal_topic: String?, item_count: Int?, item_keys: [String]) {
            self.personal_topic = personal_topic
            self.item_count = item_count
            self.item_keys = item_keys
        }
    }

    public let id: String
    public let title_ko: String
    public let body_ko: String
    public let is_synthetic: Bool
    public let kind: String
    public let severity: String
    public let status: String
    public let payload: Payload

    public init(
        id: String,
        title_ko: String,
        body_ko: String,
        is_synthetic: Bool,
        kind: String,
        severity: String,
        status: String,
        payload: Payload
    ) {
        self.id = id
        self.title_ko = title_ko
        self.body_ko = body_ko
        self.is_synthetic = is_synthetic
        self.kind = kind
        self.severity = severity
        self.status = status
        self.payload = payload
    }

    public var personal: Bool { kind == "personal_suggestion" && !is_synthetic }
    public var screenshots: Bool { personal && payload.personal_topic == "screenshots_pending" }
    public var isAppRemnants: Bool { personal && payload.personal_topic == "app_remnants" }
    public var snoozed: Bool { status == "snoozed" }
    public var urgent: Bool { !is_synthetic && severity == "urgent" }
    private var priority: Int {
        if is_synthetic { return -1 }
        return urgent ? 2 : severity == "warn" ? 1 : 0
    }

    public static func preferred(active: [Self], pinned: Self?) -> Self? {
        let first = active.max { $0.priority < $1.priority }
        guard let pinned, ["new", "queued", "notified", "seen"].contains(pinned.status)
            || (pinned.personal && pinned.snoozed) else { return first }
        guard let first else { return pinned }
        // Keep the receipt and its cancellation available unless a warning takes priority.
        return first.priority > pinned.priority ? first : pinned
    }
}

public struct StewardDeliveryDTO: Decodable, Sendable {
    public let id: String
    public let insight_id: String?
    public let category: String
    public let title_ko: String
    public let body_ko: String
    public let interval_days: Int?
    public let is_synthetic: Bool
    public let personal_topic: String?

    public init(
        id: String,
        insight_id: String? = nil,
        category: String,
        title_ko: String,
        body_ko: String,
        interval_days: Int? = nil,
        is_synthetic: Bool = false,
        personal_topic: String? = nil
    ) {
        self.id = id
        self.insight_id = insight_id
        self.category = category
        self.title_ko = title_ko
        self.body_ko = body_ko
        self.interval_days = interval_days
        self.is_synthetic = is_synthetic
        self.personal_topic = personal_topic
    }
}

public enum PersonalAction: String, Encodable, Sendable {
    case inspect
    case snooze
    case unsnooze
}

public struct StewardNotificationAction: Encodable, Sendable {
    public let action: String
    public let interval_days: Int?

    public init(action: String, interval_days: Int?) {
        self.action = action
        self.interval_days = interval_days
    }
}

public struct ConversationReply: Decodable, Sendable {
    public enum Kind: String, Decodable, Sendable {
        case search, reply, review, selection, settings, snooze, unavailable
    }

    public let kind: Kind
    public let text: String
    public let hits: [ConversationHit]
    public let selected_keys: [String]?
    public let keep_original_name: Bool?
    public let reading: ConversationReading?
    public let follow_up: String?
    public let proposal_id: String?

    public init(
        kind: Kind,
        text: String,
        hits: [ConversationHit] = [],
        selected_keys: [String]? = nil,
        keep_original_name: Bool? = nil,
        reading: ConversationReading? = nil,
        follow_up: String? = nil,
        proposal_id: String? = nil
    ) {
        self.kind = kind
        self.text = text
        self.hits = hits
        self.selected_keys = selected_keys
        self.keep_original_name = keep_original_name
        self.reading = reading
        self.follow_up = follow_up
        self.proposal_id = proposal_id
    }
}
