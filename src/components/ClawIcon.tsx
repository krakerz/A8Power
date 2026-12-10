export function ClawIcon({ size = "1em" }: { size?: number | string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
    >
      <path d="M14.5 2.5Q7.5 5.2 2.5 14.5Q10.8 8.8 14.5 2.5Z" />
      <path d="M21 2Q10 7.5 2.5 20.5Q14.2 11.7 21 2Z" />
      <path d="M21.5 9Q13.8 12.5 8.5 21.5Q17.2 15.8 21.5 9Z" />
    </svg>
  );
}
