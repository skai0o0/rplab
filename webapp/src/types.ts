export type Clock = { mode?: string; year?: number; month?: number; day?: number; hour?: number; minute?: number };

export type Message = {
  turn_id?: number;
  speaker: string;
  content: string;
  witnesses?: string[];
  channel_type?: string;
  delivery_state?: string;
  events?: unknown[];
  observers?: unknown;
  reaction_action?: string;
  ambient?: { text: string; ids?: string[]; source?: string } | null;
  in_context?: boolean;
  cmd?: string;
  /** The character message the player quoted to answer (player messages only). */
  reply_to?: { turn_id: number; speaker: string; excerpt: string };
  [key: string]: unknown;
};

export type Entity = { location_id?: string | null; sub_zone?: string; presence_mode?: string; mood?: string; transit?: { to?: string } | null };

export type Location = {
  name?: string; desc?: string; parent?: string | null; travel_min?: number;
  /** A door or a shared wall; `barrier` says what is heard through it. */
  adjacent?: ({ to: string; travel_min?: number; barrier?: string } | string)[];
  /** A way to walk or ride between two places that do not touch. */
  routes?: { to: string; travel_min?: number }[];
  /** Other names for the place, whose it is ("user" = the player) and its floor. */
  aliases?: string[]; owners?: string[]; level?: number;
};

export type SimState = {
  clock?: Clock;
  entities?: Record<string, Entity>;
  locations?: Record<string, Location>;
  state_version?: number;
  simulation_revision?: number;
  director_muted?: string[];
  /** Set while the scene is cut away from the player (rplab/pipeline/camera.py). */
  camera?: { location_id?: string; by?: string };
  [key: string]: unknown;
};

export type Character = { meta?: { name?: string; avatar?: string; aliases?: string[] } };

export type Pack = {
  format?: string;
  user?: { name?: string };
  cast?: { char_id: string }[];
  characters?: Record<string, Character>;
  locations?: Record<string, Location>;
  meta?: { name?: string };
  world?: { name?: string };
  [key: string]: unknown;
};

export type Session = {
  id: string;
  mode: string;
  title: string;
  pack: Pack;
  state: SimState;
  history: Message[];
  turn_count?: number;
  updated_at?: number;
  /** Player's 1-5 rating per character message, keyed by turn_id. */
  reactions?: Record<string, number>;
};

export type SessionMeta = { id: string; mode: string; title: string; turn_count: number; updated_at: number };

export type VaultInfo = { open: boolean; id?: string; name?: string; owner?: boolean; keys?: Record<string, boolean> };

export type StreamEvent = { type: string; [key: string]: any };

/** One step of the director's script, as the engine saved it. */
export type ScriptStep = {
  step_id: number; actor: string; location: string; via: 'in_person' | 'aside' | 'call' | 'text'; targets: string[];
  mode: 'speak' | 'act'; action_type: string; then_go: string | null; with: string[]; label?: string;
};
/** ``state.script_queue``: steps[cursor] plays next. */
export type ScriptQueue = { id: string; steps: ScriptStep[]; cursor: number; status: 'running' | 'paused' | 'done' | 'cancelled' };
/** What the queue bar shows: the steps not committed yet, the one being written first. */
export type QueueView = { id: string; status: string; active_step: number | null; steps: { index: number; actor: string; label: string }[] };
