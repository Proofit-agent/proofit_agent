export function Flight() {
  return (
    <svg className="flight" viewBox="0 0 310 137" aria-hidden="true">
      <defs>
        <linearGradient id="wing" x2="0.85" y2="0.85">
          <stop stopColor="#e3dcff" />
          <stop offset=".62" stopColor="#b1a1ff" />
          <stop offset="1" stopColor="#8971ff" />
        </linearGradient>
        <linearGradient id="fold" x1=".7" x2=".35" y2="1">
          <stop stopColor="#a599ff" />
          <stop offset=".54" stopColor="#7861f6" />
          <stop offset="1" stopColor="#5137cb" />
        </linearGradient>
        <linearGradient id="inner" x2="0" y2="1">
          <stop stopColor="#3827ad" />
          <stop offset="1" stopColor="#7760ed" />
        </linearGradient>
        <radialGradient id="shadow">
          <stop stopColor="#7560f3" stopOpacity=".29" />
          <stop offset="1" stopColor="#a291ff" stopOpacity="0" />
        </radialGradient>
        <path id="star" d="M0 -11Q1 -1 10 0Q1 1 0 11Q-1 1 -10 0Q-1 -1 0 -11Z" />
      </defs>
      <ellipse cx="167" cy="123" rx="60" ry="8" fill="url(#shadow)" />
      <path
        d="M9 89C37 117 89 113 86 89C83 67 48 88 73 105C91 117 117 105 135 85"
        stroke="#ad9af9"
        fill="none"
        strokeWidth="2"
        strokeDasharray="3 6"
        strokeLinecap="round"
      />
      <g transform="rotate(4 160 64)">
        <path
          d="M102 54Q98 51 104 49L218 8Q224 6 221 13L184 109Q182 113 178 110L145 82 130 99 130 73Z"
          fill="url(#wing)"
        />
        <path d="M130 73 219 10 145 82 130 99Z" fill="url(#inner)" />
        <path d="M130 99 151 87 145 81Z" fill="#4a37b6" />
        <path d="M145 82 220 9Q223 8 221 14L184 109Q182 113 178 110Z" fill="url(#fold)" />
        <path d="M102 51 130 73 217 11" fill="none" stroke="#efeaff" strokeWidth="1.5" />
        <path d="M146 82 218 12" stroke="#dfdbff" strokeWidth="1.6" />
      </g>
      <use href="#star" transform="translate(91 29) scale(.84)" fill="#9477fe" />
      <use href="#star" transform="translate(233 80) scale(1.15)" fill="#7963ed" />
      <use href="#star" transform="translate(250 61) scale(.57)" fill="#b7a7ff" />
      <circle cx="116" cy="18" r="2.4" fill="#c1b4ff" />
      <circle cx="259" cy="91" r="2" fill="#f2b95c" />
    </svg>
  );
}
