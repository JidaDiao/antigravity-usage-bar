export function GaugeLogo({ size = 18 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.1"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4.8 17.5a9 9 0 1 1 14.4 0" />
      <path d="M12 13.5l4.2-4.6" />
      <circle cx="12" cy="13.5" r="1.7" fill="currentColor" stroke="none" />
    </svg>
  );
}
