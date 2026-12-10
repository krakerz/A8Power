// Lucide has no claw glyph; drawn in Lucide's style (24 grid, 2 px round strokes).
export function ClawIcon({ size = "1em" }: { size?: number | string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <g transform="translate(24 0) scale(-1 1)">
        <path d="M9 2c-1.5 5-3 10-6.5 15" />
        <path d="M15 3.5c-1.5 6-3.5 12-8 18" />
        <path d="M21.5 6.5c-1.5 5-4 10-8.5 14.5" />
      </g>
    </svg>
  );
}
