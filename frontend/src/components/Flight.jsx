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
      <ellipse cx="194" cy="119" rx="47" ry="6" fill="url(#shadow)" opacity=".52" />
      <path d="M8 103C34 68 98 115 113 77C124 49 77 54 86 80C93 100 134 108 164 90"
        fill="none" stroke="#9276fa" strokeWidth="1.45" strokeDasharray="3 5" strokeLinecap="round" />
      <path d="M109 57 271 13 160 74Z" fill="url(#wing)" />
      <path d="M160 74 271 13 190 86 161 111Z" fill="url(#inner)" />
      <path d="M161 111 177 79 200 89Z" fill="#4a29ae" />
      <path d="M177 79 271 13 226 121Z" fill="url(#fold)" />
      <path d="M177 79 271 13 215 93Z" fill="#e7dfff" opacity=".28" />
      <path d="M109 57 160 74 271 13 177 79 226 121" fill="none" stroke="#fbfaff" strokeWidth="1.1" />
      <path d="M160 74 161 111 177 79" fill="none" stroke="#4122ad" strokeWidth="1" />
      <use href="#star" transform="translate(96 32) scale(.74)" fill="#906afa" />
      <use href="#star" transform="translate(278 77) scale(.75)" fill="#7c54ee" />
      <use href="#star" transform="translate(198 127) scale(.65)" fill="#9772fc" />
    </svg>
  );
}
