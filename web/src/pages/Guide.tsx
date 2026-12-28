import { Link } from "react-router-dom";

/** How to use EchoVault: the flow, each page, and how much to review. Static content. */

const SECTIONS = [
  { id: "flow", title: "How it works" },
  { id: "routine", title: "A good routine" },
  { id: "triage", title: "Triage" },
  { id: "review", title: "Review" },
  { id: "volume", title: "How much to review" },
  { id: "tutor", title: "Tutor" },
  { id: "cards", title: "Cards & Stats" },
  { id: "generate", title: "Generate" },
  { id: "experiments", title: "Experiments" },
  { id: "devices", title: "Phone & other devices" },
  { id: "faq", title: "FAQ" },
];

function Section({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section id={id} className="panel panel-pad prose guide-section">
      <h2>{title}</h2>
      {children}
    </section>
  );
}

export default function Guide() {
  return (
    <div className="page page-narrow guide">
      <div className="page-head">
        <div>
          <h1>Guide</h1>
          <div className="sub">How to use EchoVault, and how much to review</div>
        </div>
      </div>

      <nav className="guide-toc" aria-label="Contents">
        {SECTIONS.map((s) => <a key={s.id} href={`#${s.id}`}>{s.title}</a>)}
      </nav>

      <Section id="flow" title="How it works">
        <ol>
          <li><b>You write notes</b> in Obsidian. They sync to the homelab server.</li>
          <li><b>The server writes cards</b> from new or changed notes automatically every 3 days (03:00), or when you ask on <Link to="/generate">Generate</Link>.</li>
          <li><b>You triage</b> the new cards on <Link to="/triage">Triage</Link>: accept, edit, or reject. Only accepted cards join your deck.</li>
          <li><b>You review</b> due cards on <Link to="/review">Review</Link>. The scheduler (FSRS) picks the next date for each card from how well you remembered it.</li>
        </ol>
        <p>Every review is saved per device and merged, so the Obsidian plugin, this web app and your phone all see the same schedule.</p>
      </Section>

      <Section id="routine" title="A good routine">
        <ul>
          <li><b>Most days, 5–15 minutes:</b> clear what's due. Quick recall, honest rating, move on.</li>
          <li><b>Every 2–3 days, a longer session:</b> triage new cards, fix struggling cards, and spend time with the Tutor.</li>
          <li><b>Reviews first, new cards second.</b> Reviews keep what you already know; new cards add future work.</li>
          <li><b>After a break,</b> clear the backlog over a few days and pause triage until it's gone.</li>
        </ul>
      </Section>

      <Section id="triage" title="Triage">
        <p>New cards wait here, grouped by the note they came from. Nothing reaches your deck until you accept it.</p>
        <table>
          <tbody>
            <tr><td><kbd>A</kbd></td><td>Accept</td></tr>
            <tr><td><kbd>E</kbd></td><td>Edit, then accept (fix wording, answer or explanation first)</td></tr>
            <tr><td><kbd>R</kbd></td><td>Reject</td></tr>
            <tr><td><kbd>J</kbd> / <kbd>K</kbd></td><td>Next / previous card</td></tr>
            <tr><td><kbd>N</kbd></td><td>Reject every undecided card from this note (when you don't want cards from it at all)</td></tr>
            <tr><td><kbd>L</kbd></td><td>Move this note's cards to the bottom of the list for now (press again to bring them back)</td></tr>
            <tr><td><kbd>U</kbd></td><td>Undo the last decision (a whole rejected note comes back in one go)</td></tr>
            <tr><td><kbd>C</kbd></td><td>Write a comment</td></tr>
          </tbody>
        </table>
        <ul>
          <li><b>Reject freely.</b> Keep only what's worth remembering in a month. Fewer, better cards beat a big deck.</li>
          <li><b>Tag the reason</b> (too easy, duplicate, vague…). The reasons are saved and help improve card writing later.</li>
          <li><b>Pace it: about 10–15 accepts a day.</b> An accepted card is due the same day, so accepting 100 at once means 100 reviews today and waves of them for weeks. Unaccepted cards wait safely.</li>
          <li>Decisions save when you leave the page, switch apps, finish the list, or press <b>Save now</b>. Until then you can undo them.</li>
        </ul>
      </Section>

      <Section id="review" title="Review">
        <p>Answer first, then rate how it went. Multiple-choice and true/false cards are marked for you; for open questions, try to answer in your head before showing it (<kbd>space</kbd>).</p>
        <table>
          <tbody>
            <tr><td><kbd>1</kbd> Again</td><td>Forgot. The card comes back today.</td></tr>
            <tr><td><kbd>2</kbd> Hard</td><td>Remembered, but with real effort. Counts as remembered, shorter next gap.</td></tr>
            <tr><td><kbd>3</kbd> Good</td><td>Remembered normally. The usual choice.</td></tr>
            <tr><td><kbd>4</kbd> Easy</td><td>Instant. Much longer next gap.</td></tr>
          </tbody>
        </table>
        <ul>
          <li><b>Rate honestly.</b> If you guessed right, say Hard or Again. The schedule is only as good as the ratings.</li>
          <li><b>Don't study the card</b> during review. If it keeps failing, fix it later (see Cards &amp; Stats).</li>
          <li><kbd>Backspace</kbd> undoes the last rating.</li>
        </ul>
      </Section>

      <Section id="volume" title="How much to review">
        <p>The number that matters is <b>new cards per day</b>, because each one creates future reviews. At a steady pace, daily reviews settle at roughly <b>5–10× your new cards per day</b>. About 100 reviews take 20–25 minutes.</p>
        <table>
          <thead><tr><th>Time per day</th><th>Reviews per day</th><th>New cards per day</th></tr></thead>
          <tbody>
            <tr><td>10 min</td><td>~50</td><td>~5</td></tr>
            <tr><td>20 min</td><td>~100</td><td>~10</td></tr>
            <tr><td>30–40 min</td><td>~150–200</td><td>~15–20</td></tr>
          </tbody>
        </table>
        <h3>Daily, or every 2–3 days?</h3>
        <p>Each card is scheduled for the day you'd have a 90% chance of remembering it. Being late costs little on established cards, but more on new ones:</p>
        <table>
          <thead><tr><th>Card's gap</th><th>On time</th><th>1 day late</th><th>2 days late</th></tr></thead>
          <tbody>
            <tr><td>2 days (new card)</td><td>90%</td><td>87%</td><td>85%</td></tr>
            <tr><td>30 days (established)</td><td>90%</td><td>90%</td><td>90%</td></tr>
          </tbody>
        </table>
        <ul>
          <li>Reviewing every 2–3 days works; the scheduler uses the real gap. A card you remember late even gets a bigger boost.</li>
          <li>The real cost is <b>batch size</b>: the same reviews arrive in one sitting. Past 30–40 minutes, attention and rating quality drop.</li>
          <li>If you prefer fewer, longer sessions, keep each under ~40 minutes by accepting new cards slowly (~30–40 per session).</li>
          <li>Depth belongs in Triage, fixing struggling cards and the Tutor, not in review itself, which works best fast.</li>
        </ul>
        <h3>Signs you're overloaded</h3>
        <ul>
          <li>The <b>Workload</b> chart on <Link to="/stats">Stats</Link> climbs week after week: accept fewer new cards.</li>
          <li><b>Actual retention</b> falls well below 90% (under ~85%): cards are too hard or too many. Fix the struggling ones.</li>
        </ul>
      </Section>

      <Section id="tutor" title="Tutor">
        <p>A conversation partner that knows your cards and review history. It asks questions, checks your answers, and pushes on the "why".</p>
        <ul>
          <li><b>My weak spots</b>, <b>Recent mistakes</b> or <b>Quick warm-up</b> to start, or pick a topic (weakest first).</li>
          <li>Good for going deep on a topic after a review session, not as a replacement for reviews.</li>
          <li>Past sessions are under <b>Sessions</b>.</li>
        </ul>
      </Section>

      <Section id="cards" title="Cards & Stats">
        <ul>
          <li><Link to="/cards">Cards</Link> lists your whole deck. Filter by status (new, learning, mature, struggling) or type; open a card to see its history, edit it or delete it.</li>
          <li><b>Struggling</b> cards (forgotten 2+ times) usually have a wording problem: too vague, too much in one card, or missing context. Rewrite or split them, or delete them.</li>
          <li><Link to="/stats">Stats</Link> shows reviews, upcoming workload, retention against the 90% target, card maturity (mature = gap of 21+ days), difficulty, topics and the cards you forget most.</li>
          <li>Topics are the folders under <code>knowledge/</code> in your notes.</li>
        </ul>
      </Section>

      <Section id="generate" title="Generate">
        <ul>
          <li>Cards are written automatically every 3 days from notes that changed. Use <Link to="/generate">Generate</Link> to make cards now.</li>
          <li>Pick notes, choose the most cards per note, and start. Results land in Triage.</li>
          <li><b>Use the whole note</b> off (default): only content added since cards were last made. On: the whole note again.</li>
          <li>Notes edited in the last hour are skipped by the automatic run, so half-written notes aren't turned into cards.</li>
        </ul>
      </Section>

      <Section id="experiments" title="Experiments">
        <p>Two ways to test a new prompt or model against the current one (desktop: <b>Experiments</b> in the sidebar).</p>
        <ul>
          <li><b>Blind comparison</b> — pick about 5 notes. Both arms make cards from each note and you see them side by side as
            Run 1 and Run 2, shuffled per note. Mark the cards you'd keep, then pick the better set (<b>1</b>, <b>2</b> or <b>T</b> for a tie).
            Press <b>Reveal</b> to see which arm was which, how often the AI judge agreed with you, and log it to MLflow. Nothing goes to Triage.</li>
          <li><b>Live test</b> — while it runs, every generation run sends each note to arm A or B at random. Triage looks exactly
            the same, so your normal accept / reject decisions become the score. Let both arms reach about 150 decisions before
            reading anything into the numbers, then stop it (results go to MLflow).</li>
        </ul>
        <p>Prompts come from the MLflow registry. <b>@production</b> is what generation uses; registering a new version changes
          nothing until that alias moves. Test one change at a time — a prompt <i>or</i> a model, not both.</p>
      </Section>

      <Section id="devices" title="Phone & other devices">
        <ul>
          <li><b>At home or on Tailscale:</b> echovault.reoneo.dev. <b>Anywhere else</b> (work laptop, phone on mobile data): ev.reoneo.dev, which asks for an emailed one-time code.</li>
          <li><b>Install on your phone:</b> open the site in Safari, Share → Add to Home Screen. It then opens like an app.</li>
          <li>Reviews and triage work fully on the phone. Generate is in the top bar; Stats is linked from the dashboard.</li>
          <li>The Obsidian plugin reviews the same deck; all devices merge.</li>
        </ul>
      </Section>

      <Section id="faq" title="FAQ">
        <h3>How are cards grouped in Triage?</h3>
        <p>Only by the note they came from. There's no topic or AI grouping.</p>
        <h3>What about cards that feel too easy?</h3>
        <p>Ask whether you'd be sorry to forget it in six months. If you know it cold and use it every week (say, the definitions of precision and recall), reject it as <b>too easy</b>; it costs reviews and teaches nothing. If it's easy today but you'd hate to blank on it in an interview, accept it and rate it <b>Easy</b>: the gap jumps to weeks, so it costs only a few reviews a year. Better still, edit it into a harder version (when do you prefer recall over precision, and why?).</p>
        <h3>Why does Hard count as remembered?</h3>
        <p>Hard means you got it, with effort. The card's gap grows less than with Good, but it isn't treated as forgotten. Use Again when you didn't know it.</p>
        <h3>What if I skip a few days?</h3>
        <p>Nothing breaks. Overdue cards wait, and the scheduler accounts for the longer gap. Clear the backlog over a few days.</p>
        <h3>Can I edit a card after accepting it?</h3>
        <p>Yes: open it from <Link to="/cards">Cards</Link>, then edit or delete it.</p>
      </Section>
    </div>
  );
}
