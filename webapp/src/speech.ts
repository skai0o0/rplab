/**
 * Special speech in a character's reply. Markers the writer model is asked to use:
 *   > dòng tin            text message, one bubble per line (already in use)
 *   [Cuộc gọi: đã nghe]   phone call card; status: đang gọi | đã nghe | gọi nhỡ.
 *                         The lines after it, up to [Hết cuộc gọi] or the end, are said on the call.
 *   ~"lời thì thầm"~      whisper
 *   `suy nghĩ`            inner thought
 *   !!"la hét"!!          shout
 *   ---                   on its own line: start a second message (one per person addressed)
 * Text without markers renders as before. The message's delivery_state fills in when the model
 * leaves the markers out: a voice_call turn becomes a call card, a private_whisper turn whispers.
 */
import { formatRp } from './world';

export type CallStatus = 'calling' | 'answered' | 'missed';
export type Segment =
  | { kind: 'text'; text: string }
  | { kind: 'sms'; lines: string[] }
  | { kind: 'call'; status: CallStatus; body: string };

const SMS_LINE = /^\s*>\s?(.*)$/;
/** A line of only dashes: the writer split its turn into two messages (one per person addressed). */
const SPLIT_LINE = /^\s*-{3,}\s*$/;
const CALL_OPEN = /^\s*\[\s*cuộc\s+gọi\s*[:：\-–]\s*([^\]]*)\]\s*$/i;
const CALL_CLOSE = /^\s*\[\s*(?:hết|kết\s+thúc)\s+cuộc\s+gọi[^\]]*\]\s*$/i;
const CALL_STATES = new Set(['voice_call', 'video_call', 'speakerphone_call']);

export function callStatus(raw: string): CallStatus {
  const s = raw.toLowerCase();
  if (/nhỡ|lỡ|không\s+nghe|missed/.test(s)) return 'missed';
  if (/đang\s+(?:gọi|đổ)|đổ\s+chuông|calling|ringing/.test(s)) return 'calling';
  return 'answered';
}

export const CALL_LABEL: Record<CallStatus, string> = { calling: 'Đang gọi', answered: 'Đã nghe', missed: 'Gọi nhỡ' };

/** Split a reply into narration, text-message bursts and call cards. */
export function parseSpeech(content: string, deliveryState?: string): Segment[] {
  const out: Segment[] = [];
  let text: string[] = [];
  let sms: string[] | null = null;
  let call: { status: CallStatus; body: string[] } | null = null;
  const flushText = () => {
    const t = text.join('\n').replace(/^\n+|\n+$/g, '');
    if (t.trim()) out.push({ kind: 'text', text: t });
    text = [];
  };
  const flushSms = () => {
    if (sms && sms.length) out.push({ kind: 'sms', lines: sms });
    sms = null;
  };
  const flushCall = () => {
    if (call) out.push({ kind: 'call', status: call.status, body: call.body.join('\n').replace(/^\n+|\n+$/g, '') });
    call = null;
  };

  for (const line of String(content || '').split('\n')) {
    if (call) {
      if (CALL_CLOSE.test(line)) flushCall();
      else if (CALL_OPEN.test(line)) { flushCall(); call = { status: callStatus(line.match(CALL_OPEN)![1]), body: [] }; }
      else call.body.push(line);
      continue;
    }
    if (SPLIT_LINE.test(line)) { flushSms(); flushText(); continue; }
    const open = line.match(CALL_OPEN);
    if (open) { flushSms(); flushText(); call = { status: callStatus(open[1]), body: [] }; continue; }
    const m = line.match(SMS_LINE);
    if (m) {
      if (!sms) flushText();
      sms ||= [];
      if (m[1].trim()) sms.push(m[1].trim());
      continue;
    }
    if (sms && !line.trim()) continue; // a blank line inside a burst keeps the burst going
    flushSms();
    text.push(line);
  }
  flushCall();
  flushSms();
  flushText();

  // No call marker but the engine says this turn was a phone call: the whole reply is the call.
  if (deliveryState && CALL_STATES.has(deliveryState) && !out.some(s => s.kind === 'call') && out.length) {
    const body = out.filter(s => s.kind === 'text').map(s => (s as { text: string }).text).join('\n\n');
    const rest = out.filter(s => s.kind !== 'text');
    return body ? [{ kind: 'call', status: 'answered', body }, ...rest] : rest;
  }
  return out;
}

const WHISPER_SVG =
  '<svg class="sp-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
  + '<path d="M20 11.5a7.5 6.5 0 0 1-10.6 5.9L5 19l1.2-3.6A7.5 6.5 0 1 1 20 11.5Z" stroke-dasharray="2.6 2.4"/></svg>';
const THOUGHT_SVG =
  '<svg class="sp-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
  + '<path d="M7 15a4 4 0 0 1-.6-8A5 5 0 0 1 16 6a4 4 0 0 1 1 8.9H7Z"/><circle cx="7" cy="19" r="1.2"/><circle cx="4" cy="21.5" r=".6"/></svg>';

const whisper = (inner: string) => `<span class="sp-whisper">${WHISPER_SVG}<span>${inner}</span></span>`;
const stripQuotes = (t: string) => t.trim().replace(/^["“”']+|["“”']+$/g, '').trim();

/**
 * formatRp plus the inline markers. ``whisperAll`` (a private_whisper turn without ~ markers)
 * turns every spoken line, one that starts with a quote, into a whisper.
 */
export function formatSpeech(text: string, whisperAll = false): string {
  const hasWhisper = /(^|[\s(“"'*])~[^\s~]/m.test(text);
  let html = formatRp(text)
    .replace(/!!([^!\n](?:[^\n]*?[^!\n])?)!!/g, '<strong class="sp-shout">$1</strong>')
    .replace(/(^|>|[\s(“"'])~([^\s~](?:[^~\n]*?[^\s~])?)~(?=$|<|[\s.,!?;:)”"'…])/g, (_m, pre, inner) => pre + whisper(inner))
    .replace(/`([^`\n]+)`/g, (_m, inner) => `<span class="sp-thought">${THOUGHT_SVG}<span>${stripQuotes(inner)}</span></span>`);
  if (whisperAll && !hasWhisper) {
    html = html.split('<br>').map(l => (/^\s*["“]/.test(l) ? whisper(l.trim()) : l)).join('<br>');
  }
  return html;
}
