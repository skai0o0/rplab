// All icons are inline SVG (project rule: no emoji, no icon fonts).
type P = { size?: number };
const base = (size = 20) => ({
  width: size, height: size, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor',
  strokeWidth: 1.8, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const, 'aria-hidden': true,
});

export const IconChat = ({ size }: P) => (
  <svg {...base(size)}><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.4A8 8 0 1 1 21 12Z" /></svg>
);
export const IconList = ({ size }: P) => (
  <svg {...base(size)}><path d="M8 6h13M8 12h13M8 18h13" /><circle cx="3.5" cy="6" r="1" /><circle cx="3.5" cy="12" r="1" /><circle cx="3.5" cy="18" r="1" /></svg>
);
export const IconMap = ({ size }: P) => (
  <svg {...base(size)}><path d="M12 21s-7-6.2-7-12a7 7 0 0 1 14 0c0 5.8-7 12-7 12Z" /><circle cx="12" cy="9" r="2.5" /></svg>
);
export const IconGlobe = ({ size }: P) => (
  <svg {...base(size)}><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" /></svg>
);
export const IconSend = ({ size }: P) => (
  <svg {...base(size)}><path d="M4 12 20 4l-6 16-3-7-7-1Z" /></svg>
);
export const IconSpinner = ({ size }: P) => (
  <svg {...base(size)} className="spin"><path d="M12 3a9 9 0 1 1-9 9" /></svg>
);
export const IconStop = ({ size }: P) => (
  <svg {...base(size)}><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
);
export const IconRegen = ({ size }: P) => (
  <svg {...base(size)}><path d="M20 11a8 8 0 1 0-2.3 5.7" /><path d="M20 5v6h-6" /></svg>
);
export const IconEye = ({ size }: P) => (
  <svg {...base(size)}><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /></svg>
);
export const IconCopy = ({ size }: P) => (
  <svg {...base(size)}><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M5 15V5a2 2 0 0 1 2-2h10" /></svg>
);
export const IconLock = ({ size }: P) => (
  <svg {...base(size)}><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>
);
export const IconKey = ({ size }: P) => (
  <svg {...base(size)}><circle cx="8" cy="15" r="4" /><path d="m11 12 9-9M16 7l3 3" /></svg>
);
export const IconChevron = ({ size }: P) => (
  <svg {...base(size)}><path d="m9 6 6 6-6 6" /></svg>
);
export const IconClose = ({ size }: P) => (
  <svg {...base(size)}><path d="M6 6l12 12M18 6 6 18" /></svg>
);
export const IconEar = ({ size }: P) => (
  <svg {...base(size)}><path d="M7 9a5 5 0 0 1 10 0c0 3-3 4-3 7a3 3 0 0 1-6 0" /><path d="M10 9a2 2 0 0 1 4 0" /></svg>
);
export const IconClock = ({ size }: P) => (
  <svg {...base(size)}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></svg>
);
export const IconPen = ({ size }: P) => (
  <svg {...base(size)}><path d="M4 20h4L19 9l-4-4L4 16v4Z" /><path d="m13.5 6.5 4 4" /></svg>
);
export const IconPlus = ({ size }: P) => (
  <svg {...base(size)}><path d="M12 5v14M5 12h14" /></svg>
);
export const IconMinus = ({ size }: P) => (
  <svg {...base(size)}><path d="M5 12h14" /></svg>
);
export const IconTarget = ({ size }: P) => (
  <svg {...base(size)}><circle cx="12" cy="12" r="6" /><path d="M12 2v4M12 18v4M2 12h4M18 12h4" /></svg>
);
export const IconCamera = ({ size }: P) => (
  <svg {...base(size)}><path d="M3 8a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" /><path d="m15 11 6-3v8l-6-3" /></svg>
);
export const IconTrash = ({ size }: P) => (
  <svg {...base(size)}><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></svg>
);
export const IconUpload = ({ size }: P) => (
  <svg {...base(size)}><path d="M12 16V4M7 9l5-5 5 5M4 20h16" /></svg>
);
export const IconDownload = ({ size }: P) => (
  <svg {...base(size)}><path d="M12 4v12M7 11l5 5 5-5M4 20h16" /></svg>
);
export const IconPlay = ({ size }: P) => (
  <svg {...base(size)}><path d="M7 5v14l12-7L7 5Z" /></svg>
);
export const IconSpark = ({ size }: P) => (
  <svg {...base(size)}><path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6" /></svg>
);
export const IconAlert = ({ size }: P) => (
  <svg {...base(size)}><path d="M12 4 2.5 20h19L12 4Z" /><path d="M12 10v4M12 17.5v.01" /></svg>
);
export const IconBook = ({ size }: P) => (
  <svg {...base(size)}><path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3V4Z" /><path d="M5 17a3 3 0 0 1 3-3h11" /></svg>
);
export const IconPhone = ({ size }: P) => (
  <svg {...base(size)}><path d="M5 4h3.5l1.7 4.3-2.2 1.4a11 11 0 0 0 6.3 6.3l1.4-2.2L20 15.5V19a1.5 1.5 0 0 1-1.6 1.5A16.5 16.5 0 0 1 3.5 5.6 1.5 1.5 0 0 1 5 4Z" /></svg>
);
export const IconPhoneMissed = ({ size }: P) => (
  <svg {...base(size)}><path d="M5 4h3.5l1.7 4.3-2.2 1.4a11 11 0 0 0 6.3 6.3l1.4-2.2L20 15.5V19a1.5 1.5 0 0 1-1.6 1.5A16.5 16.5 0 0 1 3.5 5.6 1.5 1.5 0 0 1 5 4Z" /><path d="m15 3 6 6M21 3l-6 6" /></svg>
);
export const IconSms = ({ size }: P) => (
  <svg {...base(size)}><rect x="6" y="2.5" width="12" height="19" rx="2.5" /><path d="M10.5 18.5h3" /></svg>
);
export const IconBug = ({ size }: P) => (
  <svg {...base(size)}><rect x="7" y="8" width="10" height="12" rx="5" /><path d="M9 8a3 3 0 0 1 6 0M12 12v8M3 13h4M17 13h4M4 19l3-2M20 19l-3-2M4 7l3 2M20 7l-3 2" /></svg>
);
export const IconContinue = ({ size }: P) => (
  <svg {...base(size)}><path d="M6 5v14l9-7-9-7Z" /><path d="M18 5v14" /></svg>
);
export const IconChip = ({ size }: P) => (
  <svg {...base(size)}><rect x="6" y="6" width="12" height="12" rx="2" /><rect x="9.5" y="9.5" width="5" height="5" rx="1" /><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3" /></svg>
);
export const IconUsers = ({ size }: P) => (
  <svg {...base(size)}><circle cx="9" cy="8" r="3.2" /><path d="M3 19.5a6 6 0 0 1 12 0" /><path d="M15.5 5.2a3 3 0 0 1 0 5.6M18 14.2a5.6 5.6 0 0 1 3 5.3" /></svg>
);
export const IconLayout = ({ size }: P) => (
  <svg {...base(size)}><rect x="3" y="4" width="18" height="16" rx="2.5" /><path d="M8.5 4v16M15.5 4v16" /></svg>
);
export const IconReply = ({ size }: P) => (
  <svg {...base(size)}><path d="M10 8 5 12.5 10 17" /><path d="M5.5 12.5H14a5 5 0 0 1 5 5V19" /></svg>
);

/** Five-step satisfaction faces, 1 = rất không hài lòng … 5 = rất hài lòng. */
const MOUTHS: Record<number, string> = {
  1: 'M8 17c1.2-2.2 6.8-2.2 8 0',
  2: 'M8.5 16.2c1.4-1 5.6-1 7 0',
  3: 'M8.5 15.5h7',
  4: 'M8.5 14.6c1.4 1.3 5.6 1.3 7 0',
  5: 'M7.8 13.8c.8 3.6 7.6 3.6 8.4 0Z',
};
export const IconFace = ({ size, level }: P & { level: number }) => (
  <svg {...base(size)}>
    <circle cx="12" cy="12" r="9" />
    {level === 1 && <path d="M7.5 8.6 10 9.6M16.5 8.6 14 9.6" />}
    <circle cx="9" cy="10.5" r=".9" fill="currentColor" stroke="none" />
    <circle cx="15" cy="10.5" r=".9" fill="currentColor" stroke="none" />
    <path d={MOUTHS[level] || MOUTHS[3]} />
  </svg>
);
export const IconReact = ({ size }: P) => (
  <svg {...base(size)}><path d="M20.5 11.5A8.5 8.5 0 1 1 12.5 3.5" /><path d="M9 14.5c1.6 1.6 4.4 1.6 6 0" /><circle cx="9" cy="10" r=".8" fill="currentColor" stroke="none" /><circle cx="15" cy="10" r=".8" fill="currentColor" stroke="none" /><path d="M19 2.5v5M16.5 5h5" /></svg>
);
export const IconCheck = ({ size }: P) => (
  <svg {...base(size)}><path d="M5 12.5 9.5 17 19 7" /></svg>
);
export const IconUser = ({ size }: P) => (
  <svg {...base(size)}><circle cx="12" cy="8.5" r="3.5" /><path d="M5 20a7 7 0 0 1 14 0" /></svg>
);
export const IconFlask = ({ size }: P) => (
  <svg {...base(size)}><path d="M9 3h6M10 3v5.5L5.2 17.6A2 2 0 0 0 7 20.5h10a2 2 0 0 0 1.8-2.9L14 8.5V3" /><path d="M7.5 14h9" /></svg>
);
export const IconCode = ({ size }: P) => (
  <svg {...base(size)}><path d="m8 7-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14" /></svg>
);
export const IconArrowLeft = ({ size }: P) => (
  <svg {...base(size)}><path d="m11 6-6 6 6 6M5 12h14" /></svg>
);
export const IconSliders = ({ size }: P) => (
  <svg {...base(size)}><path d="M4 7h16M4 17h16" /><circle cx="9" cy="7" r="2.2" fill="var(--surface, #fff)" /><circle cx="15" cy="17" r="2.2" fill="var(--surface, #fff)" /></svg>
);
export const IconWand = ({ size }: P) => (
  <svg {...base(size)}><path d="M4 20 15 9M13.5 6.5l4 4M18 3v3M16.5 4.5h3M20 13v2.5M18.75 14.25h2.5M9 4v2M8 5h2" /></svg>
);
export const IconSearch = ({ size }: P) => (
  <svg {...base(size)}><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></svg>
);
