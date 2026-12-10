"""A self-contained, responsive race graphic. No external fonts or map requests."""
from html import escape


def race_banner(name, day, remaining, target, pace):
    # Keep the complete name in the accessible description for long race titles.
    title = name if len(name) <= 26 else name[:25].rstrip() + '…'
    size = min(38, 686 / max(1, len(title)))
    countdown = f'{remaining} days' if remaining else 'Race day'
    if remaining == 1:
        countdown = '1 day'
    date_label = day.strftime('%a, %b %d, %Y').upper()
    alt = f'{name}, {date_label}. {countdown}. Finish goal {target}. Goal pace {pace} per mile.'
    lanes = ''.join(
        f'<path d="M{410+i*38} 240 C{490+i*25} {107+i*8} {692+i*10} {208+i*4} 786 {85+i*16}" '
        f'stroke="{color}" stroke-width="{weight}" fill="none"/>'
        for i, (color, weight) in enumerate([
            ('#225875', 2), ('#347D91', 2), ('#50E7CB', 5), ('#328096', 2),
            ('#328096', 2), ('#FFAE77', 3), ('#225875', 2)])
    )
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 216" width="760" height="216">
    <defs>
      <linearGradient id="sky" x2="1" y2=".28"><stop stop-color="#142941"/><stop offset=".57" stop-color="#16304A"/><stop offset="1" stop-color="#236573"/></linearGradient>
      <linearGradient id="sun" x2="0" y2="1"><stop stop-color="#FFDC92"/><stop offset="1" stop-color="#FF786A"/></linearGradient>
      <clipPath id="edge"><rect width="760" height="216" rx="19"/></clipPath>
    </defs>
    <g clip-path="url(#edge)">
      <rect width="760" height="216" fill="url(#sky)"/>
      <circle cx="651" cy="85" r="58" fill="url(#sun)"/>
      <path stroke="#F9BC8D" opacity=".65" d="M546 74h109m36-14h69M583 84h136M537 91h193"/>
      <path fill="#205064" d="M477 146v-29h14V92h13v28h15V80h14v18h10v-29h11v38h31V87h11v17h25V68h8v44h32V85h21v27h33V91h13V68h12v43h20v52z"/>
      <path fill="#102A41" d="M456 158v-30h24v-17h15v20h12v-24h18v10h12V91h16v27h11V70h4V59h7V37h2v22h6v11h5v50h13V96h14v17h10V85h15v26h6V98h12v28h9V78h16v34h9V59h4V47h3V25h2v22h3v12h5v43h12v-9h11v-8h15v27h13v104H467z"/>
      <path stroke="#75C9C0" stroke-width="3" stroke-dasharray="2 5" opacity=".7" d="M570 76v38m9-38v29m94-19v23m27-46v34m-93 5v9m-108 8v8"/>
      <path fill="#102A41" d="M380 216Q475 133 558 138H760V216Z"/>
      {lanes}
      <g font-family="Arial, sans-serif" fill="#F4FAFF">
        <path fill="#5FF1CD" d="M28 25h6l-6 14h-6zm10 0h6l-6 14h-6zm10 0h6l-6 14h-6z"/>
        <text x="65" y="39" font-size="20" font-weight="700" letter-spacing="2" fill="#74F2D6">{date_label}</text>
        <text x="23" y="90" font-size="{size}" font-weight="700">{escape(title)}</text>
        <path stroke="#45647A" d="M25 114H431"/>
        <g font-size="20" fill="#D6E6F3"><text x="25" y="145">Countdown</text><text x="178" y="145">Finish goal</text><text x="328" y="145">Goal pace</text></g>
        <g font-size="28" font-weight="700"><text x="24" y="184" fill="#74F2D6">{countdown}</text><text x="177" y="184">{escape(target)}</text><text x="327" y="184">{escape(pace)}/mi</text></g>
      </g>
    </g></svg>'''
    return svg, alt
