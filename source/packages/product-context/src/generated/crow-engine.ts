/* Generated from crow-engine.schema.json. Do not edit. */
/**
 * One request per child. Every model call requires a synchronous host response. Host supplies an isolated staging directory and enforces whole-space/source/history authorization. Document revisions hash exact file bytes; request revision identifies the host bundle. Read continuation offsets count Unicode code points in utf8 text or base64 characters. ask is engineering-only. Optional byte limits are operational guards, not corpus quotas.
 */
export type CROWEngineStdioV1 =
  | Origin
  | Request
  | ModelCall
  | ModelResponse
  | Result
  | Source
  | Document
  | WriteData
  | SelectData
  | SearchData
  | ReadData
  | PatchData
  | ForgetData
  | CheckData
  | HealthData
  | AuditData
  | AskData
  | Tombstones
  | OkfMetadata
  | CubicaNoteMetadata
  | CubicaRawMetadata
  | ProfileProblem
  | SearchArgs;
export type Request = {
  [k: string]: unknown;
} & {
  version: 1;
  kind: 'request';
  id: string;
  bundle: string;
  space_id: string;
  revision: string;
  operation:
    'ingest' | 'ingest_file' | 'select' | 'search' | 'read' | 'patch' | 'forget' | 'check' | 'health' | 'audit' | 'ask';
  config?: {
    llm_model?: string;
    read_chars?: number;
    note_chars?: number;
    allow_classifier_fallback?: boolean;
    max_bundle_bytes?: number;
    max_upload_bytes?: number;
    candidate_limit?: number;
    passage_chars?: number;
    embedding_model?: string;
    embedding_only?: boolean;
    embedding_fragments?: boolean;
    embedding_cache_root?: string;
    embedding_cache_scope?: string;
    embedding_cache_provider?: string;
  };
  args: {
    [k: string]: unknown;
  };
};
export type ModelResponse = {
  [k: string]: unknown;
} & {
  version: 1;
  kind: 'model_response';
  id: string;
  ok: boolean;
  payload?: {
    [k: string]: unknown;
  };
  error?: 'policy_denied' | 'auth_denied' | 'cancelled' | 'unknown_outcome' | 'classifier_unavailable';
};
export type Result = {
  [k: string]: unknown;
} & {
  version: 1;
  kind: 'result';
  id: string;
  ok: boolean;
  space_id?: string;
  revision?: string;
  data?: {
    [k: string]: unknown;
  };
  changes?: {
    path: string;
    action: 'added' | 'modified' | 'deleted';
    sha256?: string;
  }[];
  error?:
    | 'invalid_request'
    | 'invalid_bundle'
    | 'invalid_path'
    | 'revision_conflict'
    | 'policy_denied'
    | 'auth_denied'
    | 'cancelled'
    | 'unknown_outcome'
    | 'model_failure'
    | 'unsafe_replacement'
    | 'operation_failed';
  operation?:
    'ingest' | 'ingest_file' | 'select' | 'search' | 'read' | 'patch' | 'forget' | 'check' | 'health' | 'audit' | 'ask';
};
export type CubicaNoteMetadata = OkfMetadata & {
  type: 'Note';
  id: string;
  title: string;
  description: string;
  /**
   * @minItems 1
   */
  sources: {
    id: string;
    resource: string;
    source_id?: string;
    [k: string]: unknown;
  }[];
  generated: {
    by: string;
    at: string;
    body_hash: string;
    [k: string]: unknown;
  };
  [k: string]: unknown;
};
export type CubicaRawMetadata = OkfMetadata & {
  type: 'Source';
  id: string;
  title: string;
  hash: string;
  origin: {
    source: string;
    account: string;
    id: string;
    [k: string]: unknown;
  };
  generated: {
    by: string;
    at: string;
    [k: string]: unknown;
  };
  [k: string]: unknown;
};
export type SearchArgs = {
  [k: string]: unknown;
} & {
  question?: string;
  mode?: 'ranked' | 'literal';
  where?: {
    [k: string]:
      | string
      | {
          min?: number;
          max?: number;
        };
  };
  limit?: number;
  offset?: number;
  include_sources?: boolean;
};

export interface Origin {
  source: string;
  account: string;
  id: string;
  link?: string;
  version?: string;
  modified?: string;
}
export interface ModelCall {
  version: 1;
  kind: 'model_call';
  id: string;
  request_id: string;
  channel: 'llm' | 'classifier' | 'embedder';
  op: string;
  payload: {
    [k: string]: unknown;
  };
}
export interface Source {
  id: string | null;
  resource: string;
  revision?: string;
  origin_key?: string;
  removed?: boolean;
  [k: string]: unknown;
}
export interface Document {
  space_id: string;
  id: string | null;
  path: string;
  revision: string;
  body: string;
  metadata: {
    [k: string]: unknown;
  };
  sources: Source[];
  disputed: boolean;
  encoding: 'utf8' | 'base64';
}
export interface WriteData {
  action: 'created' | 'merged' | 'unchanged';
  note: Document;
  parts: Document[];
}
export interface SelectData {
  notes: Document[];
}
export interface SearchData {
  /**
   * @maxItems 50
   */
  hits: {
    path: string;
    title: string;
    revision: string;
    match_offset?: number;
  }[];
  next_offset?: number;
}
export interface ReadData {
  document: Document;
  offset: number;
  next_offset: number | null;
  total_chars: number;
  rows?: string;
}
export interface PatchData {
  note: Document;
}
export interface ForgetData {
  removed: boolean;
  origin_key: string;
  deleted_paths: string[];
}
export interface CheckData {
  problems: {
    path: string;
    message: string;
  }[];
  profile_problems: ProfileProblem[];
}
export interface ProfileProblem {
  path: string;
  code:
    | 'invalid_markdown'
    | 'metadata_shape'
    | 'body_hash_mismatch'
    | 'raw_hash_mismatch'
    | 'missing_raw'
    | 'source_id_mismatch';
}
export interface HealthData {
  folders: {
    folder: string;
    month: string;
    filed: number;
    new_subfolders: number;
    fallbacks: number;
    share: number;
    flag: boolean;
  }[];
}
export interface AuditData {
  proposals: {
    path: string;
    id: string | null;
    title: string;
    current: string;
    proposed: string;
    confidence: number;
    applied: false;
  }[];
}
export interface AskData {
  text: string;
}
export interface Tombstones {
  origin_keys: string[];
}
export interface OkfMetadata {
  type: string;
  title?: string;
  description?: string;
  sources?: {
    id?: string;
    resource?: string;
    [k: string]: unknown;
  }[];
  generated?: {
    by?: string;
    at?: string;
    body_hash?: string;
    [k: string]: unknown;
  };
  [k: string]: unknown;
}
