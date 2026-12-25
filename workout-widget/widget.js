// Workout log: run, weights, stretch. Five sessions a week at 6:00 (Saturday 7:00), rest on Thursday and Sunday.
const settingsOf = ctx => ctx.settings ?? Object.fromEntries(Object.entries(widget.settings).map(([key, s]) => [key, s.default]));
const FULL = { maxWidth: "infinity", maxHeight: "infinity" };
const DAY = 86400000;
const dayAt = (year, month, day) => Date.UTC(year, month - 1, day) / DAY;
const FORMATS = new Map(), formatOf = (locale, options) => { const key = locale + JSON.stringify(options); if (!FORMATS.has(key)) FORMATS.set(key, new Intl.DateTimeFormat(locale, options)); return FORMATS.get(key); };
const dayOf = (when, zone) => {
  if (typeof when === "string" && /^\d{4}-\d{2}-\d{2}([T ][\d:.]+)?$/.test(when)) return dayAt(+when.slice(0, 4), +when.slice(5, 7), +when.slice(8, 10));
  if (typeof when === "number" && Math.abs(when) < 1e7) return when;
  const date = new Date(typeof when === "number" && when >= 1e9 && when < 4e9 ? when * 1000 : when ?? NaN), p = {};
  if (isNaN(date)) return NaN;
  for (const { type, value } of formatOf("en-US", { timeZone: zone, year: "numeric", month: "numeric", day: "numeric" }).formatToParts(date)) p[type] = +value;
  return dayAt(p.year, p.month, p.day);
};
const partsOf = day => { const d = new Date(day * DAY); return { year: d.getUTCFullYear(), month: d.getUTCMonth() + 1, n: d.getUTCDate(), weekday: d.getUTCDay() }; };
const sayDay = (day, locale, options = { weekday: "short", month: "short", day: "numeric" }) => formatOf(locale, { ...options, timeZone: "UTC" }).format(new Date(day * DAY));
const sayIn = n => (n === 0 ? "today" : n === 1 ? "tomorrow" : n === -1 ? "yesterday" : n > 0 ? "in " + n + " days" : -n + " days ago");
const count = (n, one, many = one + "s") => n + " " + (+n === 1 ? one : many);
const daysFrom = (first, n) => Array.from({ length: n }, (_, i) => first + i);
const midnights = (now, n = 3) => Array.from({ length: n }, (_, i) => { const d = new Date(now); return { at: new Date(d.getFullYear(), d.getMonth(), d.getDate() + i + 1).getTime() + 1000, state: {} }; });
const weekOf = (day, firstWeekday = 0) => daysFrom(day - (partsOf(day).weekday - firstWeekday + 7) % 7, 7);
const weekdayLabels = (locale, firstWeekday = 0, width = "narrow") => daysFrom(3 + firstWeekday, 7).map(day => sayDay(day, locale, { weekday: width }));
const streak = (markOf, today) => { if (markOf(today) === false) return 0; let n = 0; for (let day = markOf(today) ? today : today - 1; markOf(day) && n < 3660; day--) n++; return n; };
const system = ({ ground = { light: "#FFFFFF", dark: "#1F1F1F" }, well = { light: "#F4F4F4", dark: "#2C2C2C" }, ink = { light: "#1A1A1A", dark: "#EFEFEF" }, gray = { light: "#1A1A1AB3", dark: "#EFEFEFB3" }, accent = ink, muted = { light: "#1A1A1A9E", dark: "#EFEFEF8C" } } = {}) => {
  const t = (s, font, weight, o = {}) => Text(String(s), { font, weight, color: ink, lineLimit: 1, ...o });
  return { ground, well, ink, gray, accent, muted, t, second: (s, font = 15, o = {}) => t(s, font, "regular", { color: gray, ...o }),
    tile: (name, o = {}) => Icon(name, { font: 20, color: accent, width: 36, height: 36, background: well, cornerRadius: 12, ...o }),
    pair: (title, line, font = 15, o = {}) => VStack({ align: "leading", spacing: font > 13 ? 6 : 4, maxWidth: "infinity", frameAlign: "leading" }, t(title, font, "semibold", o), line ? t(line, font, "regular", { color: gray, ...o }) : null),
    box: (o, ...kids) => VStack({ align: "leading", spacing: 6, padding: 12, background: well, cornerRadius: 16, ...o }, kids),
    root: { containerBackground: { linear: [ground, ground] }, tint: accent, color: ink, lineGap: 3, padding: 4, ...FULL } }; };

const GREEN = { light: "#1E7B34", dark: "#30D158" };
const { t, second, tile, pair, box, ground, well, gray, muted, root } = system({ accent: GREEN });
const INK = root.color, LEFT = { textAlign: "leading", maxWidth: "infinity", frameAlign: "leading" };

// The programme. Weekdays: 0 is Sunday. Thursday and Sunday are rest days.
const PARTS = [
  { id: "run", bit: 1, name: "Run", min: 10, note: "easy pace", icon: "person-simple-run" },
  { id: "weights", bit: 2, name: "Weights", min: 15, note: "BullyJuice", icon: "barbell" },
  { id: "stretch", bit: 4, name: "Stretch", min: 10, note: "MonikaFit", icon: "person-simple-tai-chi" },
];
const PLAN = { 1: "Chest and core", 2: "Back", 3: "Upper body", 5: "Abs and arms", 6: "Full body mobility" };
const EXTRA = "Extra session";   // a session on a rest day, with no missed day to make up
const START = { 1: 6, 2: 6, 3: 6, 5: 6, 6: 7 };   // the hour each session starts: 6:00 on weekdays, 7:00 on Saturday
const clock = (hour, ctx) => (ctx.units?.hours === 12 ? (hour % 12 || 12) + (hour < 12 ? " AM" : " PM") : hour + ":00");
const REST = "Thu and Sun";
const FIRST = dayAt(2027, 1, 4);   // day one: Monday 4 January 2027. Ticks before it are practice: they show, and count for no week or streak
// The videos he picked. BullyJuice by the day's focus, with its minutes. MonikaFit by weekday, and the evening one from 17:00 while the stretch is open.
const watch = id => "https://www.youtube.com/watch?v=" + id;
const WEIGHTS = { "Chest and core": ["bjNkTB4u9Pw", 10], "Back": ["Hv0KEu9ktzU", 10], "Upper body": ["UNbspSlRL3o", 15], "Abs and arms": ["K7RFdtPi2oU", 15], "Full body mobility": ["BMELYo3oelI", 15], [EXTRA]: ["aSwN0hogDu8", 20] };
const NECK = "TAPDymxw6nA", EVENING = "aKv21vy16uA", STRETCH = { 1: "iRr5_3TIGtQ", 2: NECK, 3: "n2pqrPugkrU", 5: NECK, 6: "Aeat6h-TGAQ" };
const hourOf = ctx => +formatOf("en-US", { timeZone: ctx.timeZone, hour: "numeric", hourCycle: "h23" }).format(new Date(ctx.now));
const minOf = (part, focus) => (part.id === "weights" ? WEIGHTS[focus]?.[1] ?? part.min : part.min);
const videoOf = (part, d) => (part.id === "weights" ? watch((WEIGHTS[d.focus] ?? WEIGHTS[EXTRA])[0]) : part.id === "stretch" ? watch(d.late ? EVENING : STRETCH[d.weekday] ?? NECK) : null);
const bits = mask => (mask & 1) + (mask >> 1 & 1) + (mask >> 2 & 1);

const read = ctx => {
  const goal = settingsOf(ctx).weeklyGoal, log = ctx.state.log ?? {}, today = dayOf(ctx.now, ctx.timeZone), mask = log[today] ?? 0;
  const week = weekOf(today, 1), weekday = partsOf(today).weekday, full = day => log[day] === 7;
  const missed = week.find(day => day < today && PLAN[partsOf(day).weekday] && !((log[day] ?? 0) & 2));
  const rest = !PLAN[weekday] && !mask;
  const focus = PLAN[weekday] ?? (missed !== undefined ? PLAN[partsOf(missed).weekday] : EXTRA);
  const late = hourOf(ctx) >= 17 && !(mask & 4);   // evening, and the stretch still to do
  const counted = day => day >= FIRST && full(day), wait = FIRST - today;   // wait: the days until day one
  const done = week.filter(counted).length, thisWeek = Math.floor((today + 3) / 7);
  const hit = w => daysFrom(w * 7 - 3, 7).filter(counted).length >= goal;
  const starts = options => "Starts " + sayDay(FIRST, ctx.locale, options);
  const run = streak(w => (w === thisWeek ? hit(w) || undefined : hit(w)), thisWeek);
  const next = PARTS.find(p => !(mask & p.bit)), n = bits(mask), order = ctx.state.order?.day === today ? ctx.state.order.ids : [];
  const ticked = PARTS.filter(p => mask & p.bit), last = ticked.find(p => p.id === order.filter(id => ticked.some(p => p.id === id)).at(-1)) ?? ticked.at(-1);   // the part ticked last, for Undo
  const at = START[weekday] !== undefined && !mask ? clock(START[weekday], ctx) : null;   // the start time, until the first tick of the day
  return { goal, log, today, mask, week, weekday, rest, focus, late, done, run, next, n, all: !next, full, last, at,
    hero: rest ? "Rest day" : next ? next.name + " " + minOf(next, focus) + " min" : "All done",
    label: rest ? sayDay(today, ctx.locale, { weekday: "long" }) : at ? focus + " · " + at : focus,
    weekLine: wait > 0 ? starts({ weekday: "short", day: "numeric", month: "short" }) : done + " of " + goal + " this week",
    shortLine: wait > 0 ? starts({ day: "numeric", month: "short" }) : done + " of " + goal + " days",
    lockLine: wait > 0 ? starts({ day: "numeric", month: "short" }) : done + " of " + goal + " this week",
    streakLine: wait > 0 ? sayIn(wait) : run > 0 ? count(run, "week") + " streak" : Math.max(goal - done, 0) + " to go" };
};

widget = {
  layout: 2,
  settings: { weeklyGoal: { title: "Weekly goal", type: "number", min: 1, max: 7, step: 1, default: 5 } },
  initialState: { log: {}, order: { day: 0, ids: [] } },
  refreshMinutes: 720,
  timeline(ctx) {   // each midnight, and 17:00, when the stretch moves to the evening video
    const d = new Date(ctx.now), evenings = [0, 1, 2].map(i => ({ at: new Date(d.getFullYear(), d.getMonth(), d.getDate() + i, 17).getTime() + 1000, state: {} }));
    return [...midnights(ctx.now), ...evenings.filter(e => e.at > ctx.now)].sort((a, b) => a.at - b.at);
  },
  actions: {
    tick(ctx, a) {
      const s = ctx.state, day = dayOf(ctx.now, ctx.timeZone), part = PARTS.find(p => p.id === a?.id);
      if (!part) return;
      const mask = (s.log ?? {})[day] ?? 0;
      if (!!(mask & part.bit) === !!a.on) return;   // a tap on an old picture
      const log = { ...(s.log ?? {}) }, value = a.on ? mask | part.bit : mask & ~part.bit;
      if (value) log[day] = value; else delete log[day];
      s.log = Object.fromEntries(Object.entries(log).slice(-400));   // one entry a day, the last 400 days
      const ids = (s.order?.day === day ? s.order.ids : []).filter(id => id !== part.id);
      s.order = { day, ids: a.on ? [...ids, part.id] : ids };
    },
  },
  // Lock Screen: the small one and the wide one below the time, and the line above it. They show today's parts and the week.
  lockScreen: {
    circular: ctx => { const d = read(ctx); return Gauge({ value: d.n, max: 3, valueLabel: String(d.n), label: "Parts", style: "circularCapacity" }); },
    rectangular: ctx => { const d = read(ctx); return VStack({ align: "leading", spacing: 0, maxWidth: "infinity", frameAlign: "leading" },
      Text("Workout", { font: 15, weight: "semibold", lineLimit: 1 }),
      Text(d.rest ? "Rest day" : d.n + " of 3 today", { font: 15, lineLimit: 1 }),
      Text(d.lockLine, { font: 15, lineLimit: 1, color: "secondary" })); },
    inline: ctx => { const d = read(ctx); return Text(d.rest ? "Rest day, " + d.done + "/" + d.goal + " this week" : "Workout " + d.n + " of 3 today"); },
  },
  extraWide: ctx => widget.render(ctx),
  render(ctx) {
    const d = read(ctx), f = ctx.family, W = ctx.width, H = ctx.height, isOn = p => !!(d.mask & p.bit);
    const base = { ...root, align: "leading", spacing: 0, padding: { horizontal: 4, top: 4 } };
    const mark = (p, on, o = {}) => Icon(on ? "check-circle" : "circle", { style: on ? "fill" : "bold", font: 20, color: on ? GREEN : gray, label: (on ? "Done, " : "Not done, ") + p.name, ...o });
    const tap = (p, ...label) => Button({ action: "tick", args: { id: p.id, on: !isOn(p) } }, label);

    // small: what is next, the week, one button that ticks it, and Undo
    if (f === "small") {
      return VStack(base,
        second(d.rest ? d.label : d.at ? "Today " + d.at : d.next ? "Next up" : "Today", 15, LEFT),
        t(d.rest ? "Rest day" : d.next ? d.next.name : "All done", 17, "semibold", { ...LEFT, padding: { top: 4 }, accentable: true, color: d.all ? GREEN : INK }),
        second(d.shortLine, 15, { ...LEFT, padding: { top: 4 } }),
        Spacer({ minLength: 8 }),
        HStack({ spacing: 8, margin: { horizontal: -4 } },
          Button({ action: "tick", args: { id: (d.next ?? PARTS[2]).id, on: true }, hidden: d.all },
            HStack({ height: 40, maxWidth: "infinity", padding: { horizontal: 12 }, background: INK, clip: "capsule" }, t(d.rest ? "Log run" : "Done", 15, "semibold", { color: ground }))),
          Button({ action: "tick", args: { id: (d.last ?? PARTS[0]).id, on: false }, hidden: !d.last }, Icon("arrow-bend-up-left", { label: "Undo", font: 17, color: gray, width: 32, height: 32 }))));
    }

    const head = VStack({ align: "leading", spacing: 2, maxWidth: "infinity", frameAlign: "leading" }, second(d.label, 15, LEFT),
      t(d.hero, 28, "bold", { ...LEFT, minScale: 0.8, accentable: true, color: d.all ? GREEN : INK }));
    const play = (p, on) => { const url = on && p ? videoOf(p, d) : null;
      return url ? Link(url, tile("play", { style: "fill", label: "Watch the " + p.name.toLowerCase() + " video" })) : tile("play", { style: "fill", hidden: true }); };

    // The week: seven days, each filled by its parts done.
    const labels = weekdayLabels(ctx.locale, 1), index = d.week.indexOf(d.today);
    const dots = (w, dot) => Dots({ data: d.week.map(day => (day > d.today ? 0 : bits(d.log[day] ?? 0) / 3)), columns: 7, gap: 0.3, shape: "circle", color: GREEN, today: index, width: w, height: dot });

    // medium: the head with its video, the week, and the three parts as wells
    if (f === "medium") {
      const w = (W - 32 - 16) / 3;
      const cell = p => tap(p, HStack({ spacing: 4, width: w, height: 40, padding: { horizontal: 8 }, background: well, cornerRadius: 12 }, t(p.name, 13, "semibold", LEFT), mark(p, isOn(p), { font: 17 })));
      return VStack(base,
        HStack({ align: "top", spacing: 8 }, head, play(d.next, !d.rest)),
        HStack({ spacing: 8, padding: { top: 4 } }, second(d.weekLine, 15, LEFT), dots(123.2, 14)),
        Spacer({ minLength: 8 }),
        HStack({ spacing: 8, margin: { horizontal: -4 } }, PARTS.map(cell)));
    }

    const weekBlock = w => { const dot = w / 8.8; return VStack({ align: "leading", spacing: 0, width: w },
      HStack({ spacing: 8, width: w }, second(d.weekLine, 15, LEFT), second(d.streakLine, 15, { fixedSize: true })),
      HStack({ spacing: dot * 0.3, padding: { top: 8, bottom: 4 } }, labels.map(l => t(l, 13, "regular", { color: muted, width: dot, textAlign: "center" }))),
      dots(w, dot)); };
    // The plan: the five sessions of the week.
    const plan = w => VStack({ align: "leading", spacing: 6, width: w },
      HStack({ spacing: 8, width: w }, second("Plan", 15, LEFT), second("Rest " + REST, 15, { fixedSize: true })),
      d.week.filter(day => PLAN[partsOf(day).weekday]).map(day => { const now = day === d.today, color = now ? INK : d.full(day) ? muted : gray;
        return HStack({ spacing: 12, width: w, height: 20 }, t(sayDay(day, ctx.locale, { weekday: "short" }), 13, now ? "semibold" : "regular", { color, width: 36, textAlign: "leading", frameAlign: "leading" }),
          t(PLAN[partsOf(day).weekday], 13, now ? "semibold" : "regular", { ...LEFT, color }), t(clock(START[partsOf(day).weekday], ctx), 13, now ? "semibold" : "regular", { color, fixedSize: true }), Icon("check", { font: 17, color: GREEN, label: d.full(day) ? "Done" : "Not done", hidden: !d.full(day) })); }));
    const row = h => p => HStack({ spacing: 8, height: h, maxWidth: "infinity" },
      tap(p, HStack({ spacing: 12, height: h, maxWidth: "infinity" }, mark(p, isOn(p)), pair(p.name, minOf(p, d.focus) + " min · " + (p.id === "stretch" && d.late ? "evening stretch" : p.note), 15, isOn(p) ? { color: muted } : {}))), play(p, true));
    const rows = h => List({ id: "parts", spacing: 0 }, PARTS.map(row(h)));

    // iPad: the day and the week at the left, the plan and the parts at the right
    if (f === "extraWide") {
      const w = (W - 40 - 32) / 2, h = 52;
      const fact = (label, value) => box({ maxWidth: "infinity", cornerRadius: 10 }, second(label, 13), t(value, 15, "semibold"));
      return HStack({ ...base, padding: 4, align: "top", spacing: 32 },
        VStack({ align: "leading", spacing: 0, width: w, maxHeight: "infinity" }, head, Spacer({ minLength: 8 }), weekBlock(w), Spacer({ minLength: 8 }),
          HStack({ spacing: 8, width: w }, fact("Week streak", count(d.run, "week")), fact("Rest days", REST))),
        VStack({ align: "leading", spacing: 0, width: w }, VStack({ align: "leading", spacing: 0, height: H - 40 - 3 * h }, plan(w), Spacer({ minLength: 8 })), rows(h)));
    }

    // large and extraLarge: the head and the week on top, in extraLarge the plan too, then the three parts
    const xl = f === "extraLarge", h = xl ? 56 : 52, w = W - 40;
    return VStack(base,
      VStack({ align: "leading", spacing: 0, height: H - 36 - 3 * h }, head, Spacer({ minLength: 8 }), weekBlock(w), Spacer({ minLength: 8 }), xl ? plan(w) : null, xl ? Spacer({ minLength: 8 }) : null),
      rows(h));
  },
};
