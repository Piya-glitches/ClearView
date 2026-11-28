export default function Logo({ size = 34, text = true }) {
  return (
    <span className="logo" aria-label="ClearView">
      <svg width={size} height={size} viewBox="0 0 40 40" aria-hidden>
        <rect width="40" height="40" rx="11" fill="#1c2f6b" />
        <circle cx="20" cy="20" r="10" fill="none" stroke="#fff" strokeWidth="2.5" />
        <path d="M14.5 22l3.6-3.8 2.6 2.4 4.8-5.2" fill="none" stroke="#5fd08f" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M28 28l4.5 4.5" stroke="#fff" strokeWidth="2.8" strokeLinecap="round" />
      </svg>
      {text && <b>ClearView</b>}
    </span>
  )
}
