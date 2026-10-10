/**
 * Meal tracker Telegram bot — Google Apps Script version.
 *
 * Runs free in Google's cloud, always on. Data lives in the Google Sheet this
 * script is attached to (tabs: Profiles, Meals, Exercise, Foods, Chats).
 * Setup steps: see SETUP.md next to this file.
 */

// ====== 1. FILL THESE IN ==================================================
const BOT_TOKEN = 'PASTE_YOUR_BOT_TOKEN_HERE';
const WEB_APP_URL = 'PASTE_YOUR_WEB_APP_URL_HERE';
// ==========================================================================

// Optional settings
const SUMMARY_HOUR = 21; // nightly summary in group chats, around HH:30 (script time zone). -1 = off
const MAX_PEOPLE = 2; // only this many people can /setup. Delete a row in Profiles to free a slot.

const ACTIVITY = { sedentary: 1.2, light: 1.375, moderate: 1.55, active: 1.725, very: 1.9 };
const ACTIVITY_LABEL = {
  sedentary: 'Sedentary (desk job)', light: 'Light (1-3x/week)', moderate: 'Moderate (3-5x/week)',
  active: 'Active (6-7x/week)', very: 'Very active (physical job)',
};
const MIN_KCAL = { female: 1200, male: 1500 };
const KCAL_PER_KG_FAT = 7700;
const PROTEIN_OK = 0.9; // protein met at >= 90% of target
const OVER_OK = 1.1; // carbs/fat fine up to 110% of target

const HEADERS = {
  Profiles: ['user_id', 'name', 'sex', 'age', 'height_cm', 'weight_kg', 'activity', 'deficit',
    'tdee', 'kcal', 'protein', 'carbs', 'fat', 'custom'],
  Meals: ['date', 'time', 'user_id', 'name', 'items', 'kcal', 'protein', 'carbs', 'fat',
    'chat_id', 'bot_msg_id', 'typed'],
  Exercise: ['date', 'user_id', 'name', 'kcal', 'note'],
  Foods: ['names (separate with |)', 'serving_g', 'unit', 'kcal', 'protein', 'carbs', 'fat'],
  Chats: ['chat_id', 'user_id'],
};

const HELP = [
  '<b>Meal tracker</b> 🍽',
  '',
  '<b>1. Set up</b> (each person, once)',
  '<code>/setup female 30 165 62 light 500</code>',
  'sex · age · height cm · weight kg · activity · daily deficit',
  'activity: sedentary, light, moderate, active, very',
  'deficit: 500 ≈ 0.45 kg/week · 0 = maintain · -300 = gain',
  '',
  '<b>2. Log meals</b> — photo with a caption, or a message starting with +',
  '<code>+ 450 30 40 15</code>  ← kcal protein carbs fat',
  '<code>+ chicken rice, kopi c</code>  ← I look it up',
  '<code>+ salmon 150g, rice 1 bowl, 2 eggs</code>',
  '<code>+ protein bar 200kcal 20p 22c 7f</code>',
  '(In a private chat with me, no + needed.)',
  '',
  '↩️ Reply to my meal message to replace it, or reply <i>add kopi</i> to add to it.',
  '',
  '<b>More</b>',
  '/today · /week · /undo',
  '/exercise 300 — calories burned (raises today\'s allowance)',
  '/weight 61.5 · /macros 1500 120 140 45 · /macros reset',
  '/food rice — look up · /addfood name kcal protein carbs fat',
  '/profile · /whoami',
].join('\n');

// ==========================================================================
// One-time setup: run this from the editor (select "setup" → Run)
// ==========================================================================
function setup() {
  if (BOT_TOKEN.indexOf('PASTE') === 0) throw new Error('Paste your bot token into BOT_TOKEN first.');
  if (WEB_APP_URL.indexOf('https://script.google.com/') !== 0) {
    throw new Error('Paste your Web app URL (from Deploy) into WEB_APP_URL first.');
  }
  const ss = SpreadsheetApp.getActive();
  Object.keys(HEADERS).forEach(function (name) {
    let sh = ss.getSheetByName(name);
    if (!sh) sh = ss.insertSheet(name);
    if (sh.getLastRow() === 0) {
      sh.appendRow(HEADERS[name]);
      sh.setFrozenRows(1);
    }
  });
  // Keep dates/times as plain text so Sheets doesn't reformat them
  ss.getSheetByName('Meals').getRange('A:B').setNumberFormat('@');
  ss.getSheetByName('Exercise').getRange('A:A').setNumberFormat('@');

  const foods = ss.getSheetByName('Foods');
  if (foods.getLastRow() === 1) {
    const rows = BUILTIN_FOODS.map(function (f) { return f.slice(); });
    foods.getRange(2, 1, rows.length, 7).setValues(rows);
  }

  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'dailySummary') ScriptApp.deleteTrigger(t);
  });
  if (SUMMARY_HOUR >= 0) {
    ScriptApp.newTrigger('dailySummary').timeBased().atHour(SUMMARY_HOUR).nearMinute(30)
      .everyDays(1).create();
  }

  const hook = tg('setWebhook', {
    url: WEB_APP_URL, drop_pending_updates: true, allowed_updates: ['message'],
  });
  if (!hook.ok) throw new Error('Telegram setWebhook failed: ' + JSON.stringify(hook));
  tg('setMyCommands', {
    commands: [
      { command: 'today', description: "Today's totals" },
      { command: 'week', description: 'Last 7 days' },
      { command: 'undo', description: 'Remove your last meal' },
      { command: 'exercise', description: 'Add calories burned' },
      { command: 'weight', description: 'Log your weight' },
      { command: 'food', description: 'Look up a food' },
      { command: 'setup', description: 'Set up your profile' },
      { command: 'help', description: 'How to use' },
    ],
  });
  const me = tg('getMe', {});
  console.log('✅ All set! Time zone: ' + tz() + '. Open Telegram and send /start to @' +
    me.result.username);
}

// Run this from the editor if the bot stops answering: it shows Telegram's view.
function checkWebhook() {
  console.log(JSON.stringify(tg('getWebhookInfo', {}).result, null, 2));
}

// ==========================================================================
// Telegram webhook entry point
// ==========================================================================
function doPost(e) {
  try {
    const update = JSON.parse(e.postData.contents);
    // Telegram can resend an update; only handle each one once.
    const cache = CacheService.getScriptCache();
    const key = 'u' + update.update_id;
    if (!cache.get(key)) {
      cache.put(key, '1', 21600);
      const lock = LockService.getScriptLock();
      lock.waitLock(25000);
      try {
        handleUpdate(update);
      } finally {
        lock.releaseLock();
      }
    }
  } catch (err) {
    console.error(err && err.stack ? err.stack : err);
  }
  // HtmlService answers with a plain 200. (ContentService answers with a 302
  // redirect, which Telegram treats as a failure and keeps retrying.)
  return HtmlService.createHtmlOutput('ok');
}

function handleUpdate(update) {
  const msg = update.message;
  if (!msg || !msg.from || msg.from.is_bot) return;
  const text = (msg.text || msg.caption || '').trim();
  const ctx = {
    msg: msg, chatId: msg.chat.id, user: msg.from, text: text,
    isPrivate: msg.chat.type === 'private', day: dayOf(msg.date),
  };

  if (text.charAt(0) === '/') {
    const first = text.split(/\s+/)[0];
    const cmd = first.slice(1).split('@')[0].toLowerCase();
    ctx.args = text.slice(first.length).trim();
    const open = { start: cmdHelp, help: cmdHelp, whoami: cmdWhoami, setup: cmdSetup };
    const member = {
      profile: cmdProfile, macros: cmdMacros, weight: cmdWeight, exercise: cmdExercise,
      log: cmdLog, l: cmdLog, undo: cmdUndo, today: cmdToday, week: cmdWeek,
      food: cmdFood, addfood: cmdAddFood,
    };
    if (open[cmd]) return open[cmd](ctx);
    if (member[cmd]) {
      if (!requireProfile(ctx)) return;
      return member[cmd](ctx);
    }
    return;
  }

  if (msg.reply_to_message) return handleReply(ctx);

  if (msg.photo) {
    if (!requireProfile(ctx)) return;
    if (text) return logMeal(ctx, text.replace(/^\+\s*/, ''));
    const sent = send(ctx.chatId, '📸 What was it? <b>Reply to this</b> with the numbers ' +
      '(<i>450 30 40 15</i>) or the food (<i>chicken rice, kopi c</i>).', msg.message_id);
    if (sent) CacheService.getScriptCache().put(promptKey(ctx.chatId, sent), String(ctx.user.id), 21600);
    return;
  }
  if (text.charAt(0) === '+') {
    if (!requireProfile(ctx)) return;
    return logMeal(ctx, text.slice(1).trim());
  }
  if (ctx.isPrivate && text) {
    if (!requireProfile(ctx)) return;
    return logMeal(ctx, text);
  }
}

function requireProfile(ctx) {
  ctx.profile = getProfile(ctx.user.id);
  if (ctx.profile) {
    if (!ctx.isPrivate) addChatMember(ctx.chatId, ctx.user.id);
    return true;
  }
  if (countProfiles() < MAX_PEOPLE) {
    reply(ctx, 'Set up your profile first, e.g.\n<code>/setup female 30 165 62 light 500</code>\n' +
      'Send /help for what each number means.');
  }
  return false; // strangers past MAX_PEOPLE are silently ignored
}

function promptKey(chatId, messageId) {
  return 'p' + chatId + ':' + messageId;
}

// ==========================================================================
// Commands
// ==========================================================================
function cmdHelp(ctx) {
  reply(ctx, HELP);
}

function cmdWhoami(ctx) {
  reply(ctx, esc(ctx.user.first_name) + ', your user ID is <code>' + ctx.user.id + '</code>');
}

function cmdSetup(ctx) {
  const existing = getProfile(ctx.user.id);
  if (!existing && countProfiles() >= MAX_PEOPLE) return; // bot is full
  const words = ctx.args.toLowerCase().split(/\s+/).filter(String);
  let sex = null, activity = null;
  const nums = [];
  words.forEach(function (w) {
    if (/^(f|female|woman)$/.test(w)) sex = 'female';
    else if (/^(m|male|man)$/.test(w)) sex = 'male';
    else if (ACTIVITY[w]) activity = w;
    else if (w === 'very_active' || w === 'veryactive') activity = 'very';
    else if (/^-?\d+(\.\d+)?(kg|cm|y|yo|yrs)?$/.test(w)) nums.push(parseFloat(w));
  });
  const age = nums[0], height = nums[1], weight = nums[2];
  const deficit = nums.length > 3 ? nums[3] : 500;
  const valid = sex && activity && age >= 13 && age <= 100 && height >= 120 && height <= 230 &&
    weight >= 30 && weight <= 300 && deficit >= -1500 && deficit <= 1500;
  if (!valid) {
    return reply(ctx, 'Send it all in one line:\n<code>/setup female 30 165 62 light 500</code>\n\n' +
      '• sex: female / male\n• age\n• height in cm\n• weight in kg\n' +
      '• activity: sedentary, light, moderate, active, very\n' +
      '• daily deficit in kcal (500 ≈ 0.45 kg/week; 0 = maintain; -300 = gain)');
  }
  const p = {
    user_id: ctx.user.id, name: ctx.user.first_name, sex: sex, age: age, height_cm: height,
    weight_kg: weight, activity: activity, deficit: Math.round(deficit), custom: false,
  };
  Object.assign(p, computeTargets(p));
  saveProfile(p);
  if (!ctx.isPrivate) addChatMember(ctx.chatId, ctx.user.id);
  let note = '';
  if (p.kcal > p.tdee - p.deficit) {
    note = '\n\n<i>Target raised to a safe minimum, so your real deficit is smaller.</i>';
  }
  reply(ctx, profileText(p) + note + '\n\nAll set! Log a meal: <code>+ 450 30 40 15</code> or ' +
    '<code>+ chicken rice, kopi c</code>, or send a photo with a caption.');
}

function cmdProfile(ctx) {
  reply(ctx, profileText(ctx.profile));
}

function cmdMacros(ctx) {
  const p = ctx.profile;
  if (ctx.args.toLowerCase() === 'reset') {
    p.custom = false;
    Object.assign(p, computeTargets(p));
  } else {
    const n = ctx.args.split(/[\s,\/]+/).map(Number);
    if (n.length !== 4 || n.some(isNaN)) {
      return reply(ctx, 'Usage: <code>/macros kcal protein carbs fat</code>\n' +
        'e.g. <code>/macros 1500 120 140 45</code> · <code>/macros reset</code>');
    }
    p.kcal = n[0]; p.protein = n[1]; p.carbs = n[2]; p.fat = n[3];
    p.custom = true;
    p.deficit = p.tdee - p.kcal;
  }
  saveProfile(p);
  reply(ctx, profileText(p));
}

function cmdWeight(ctx) {
  const w = parseFloat(ctx.args);
  if (!(w >= 30 && w <= 300)) return reply(ctx, 'Usage: <code>/weight 61.5</code>');
  const p = ctx.profile;
  const before = p.weight_kg;
  p.weight_kg = w;
  const t = computeTargets(p);
  p.tdee = t.tdee;
  if (!p.custom) Object.assign(p, t);
  saveProfile(p);
  const diff = w - before;
  reply(ctx, '⚖️ ' + w + ' kg' + (diff ? ' (' + (diff > 0 ? '+' : '') + diff.toFixed(1) + ' kg)' : '') +
    '\nTargets: ' + fmt(p.kcal) + ' kcal · P ' + p.protein + 'g · C ' + p.carbs + 'g · F ' + p.fat + 'g');
}

function cmdExercise(ctx) {
  const m = ctx.args.match(/^(\d+(?:\.\d+)?)\s*(?:kcal|cal)?\s*(.*)$/i);
  if (!m) return reply(ctx, 'Usage: <code>/exercise 300 run</code> (calories burned)');
  sheet('Exercise').appendRow([ctx.day, ctx.user.id, ctx.user.first_name, Number(m[1]), m[2] || '']);
  reply(ctx, '🏃 +' + m[1] + ' kcal burned.\n\n' + statusBlock(ctx.profile, dayStatus(ctx.profile, ctx.day)));
}

function cmdLog(ctx) {
  if (!ctx.args) return reply(ctx, 'Usage: <code>/log 450 30 40 15</code> or <code>/log chicken rice</code>');
  logMeal(ctx, ctx.args);
}

function cmdUndo(ctx) {
  const meals = mealRows().filter(function (m) {
    return m.user_id == ctx.user.id && m.date === ctx.day;
  });
  if (!meals.length) return reply(ctx, 'Nothing to undo today.');
  const last = meals[meals.length - 1];
  sheet('Meals').deleteRow(last.row);
  reply(ctx, '🗑 Removed <b>' + esc(last.name) + '</b> (' + fmt(last.kcal) + ' kcal).\n\n' +
    statusBlock(ctx.profile, dayStatus(ctx.profile, ctx.day)));
}

function cmdToday(ctx) {
  const people = ctx.isPrivate ? [ctx.profile] : chatProfiles(ctx.chatId);
  reply(ctx, '📅 <b>' + prettyDay(ctx.day) + '</b>\n\n' + todayText(people, ctx.day, false));
}

function cmdWeek(ctx) {
  const people = ctx.isPrivate ? [ctx.profile] : chatProfiles(ctx.chatId);
  const days = [];
  for (let i = 6; i >= 0; i--) days.push(dayOf(Date.now() / 1000 - i * 86400));
  const meals = mealRows();
  const blocks = people.map(function (p) {
    const lines = ['👤 <b>' + esc(p.name) + '</b> (target ' + fmt(p.kcal) + ')'];
    let total = 0, logged = 0;
    days.forEach(function (d) {
      const has = meals.some(function (m) { return m.user_id == p.user_id && m.date === d; });
      const label = '<code>' + Utilities.formatDate(parseDay(d), tz(), 'EEE') + '</code>';
      if (!has) return lines.push(label + '  —');
      const s = dayStatus(p, d, meals);
      logged++;
      total += s.deficit;
      lines.push(label + ' ' + fmt(s.kcal) + ' kcal ' + (s.calOk ? '✅' : '❌') +
        (s.proteinOk ? '💪' : '') + ' deficit ' + fmt(s.deficit));
    });
    if (logged) {
      lines.push('Total deficit: <b>' + fmt(total) + ' kcal</b> over ' + logged + ' days (≈ ' +
        (total / KCAL_PER_KG_FAT).toFixed(2) + ' kg)');
    }
    return lines.join('\n');
  });
  reply(ctx, '📈 <b>Last 7 days</b>  ✅ under target · 💪 protein hit\n\n' + blocks.join('\n\n'));
}

function cmdFood(ctx) {
  if (!ctx.args) return reply(ctx, 'Usage: <code>/food rice</code>');
  const q = normalize(ctx.args);
  const hits = loadFoods().filter(function (f) {
    return f.aliases.some(function (a) { return a.indexOf(q) >= 0; });
  }).slice(0, 10);
  if (!hits.length) return reply(ctx, 'Nothing like “' + esc(ctx.args) + '”. Add it with /addfood.');
  reply(ctx, hits.map(foodLine).join('\n'));
}

function cmdAddFood(ctx) {
  // /addfood <name> [<N>g] <kcal> [<protein> <carbs> <fat>]
  const parts = ctx.args.split(/\s+/).filter(String);
  const nums = [];
  while (parts.length && nums.length < 4 && /^\d+(\.\d+)?$/.test(parts[parts.length - 1])) {
    nums.unshift(Number(parts.pop()));
  }
  let servingG = '', unit = 'piece';
  const mass = parts.length && parts[parts.length - 1].toLowerCase().match(/^(\d+(?:\.\d+)?)(g|ml)$/);
  if (mass) {
    parts.pop();
    servingG = Number(mass[1]);
    unit = mass[1] + mass[2];
  }
  const name = parts.join(' ').toLowerCase();
  if (!name || (nums.length !== 1 && nums.length !== 4)) {
    return reply(ctx, 'Usage: <code>/addfood name [amount] kcal [protein carbs fat]</code>\n' +
      '• <code>/addfood mcspicy 529 26 46 26</code> — per item\n' +
      '• <code>/addfood granola 100g 450 10 60 18</code> — per 100g\n' +
      '• <code>/addfood kueh lapis 150</code> — calories only\n' +
      'You can also edit the Foods tab in the Google Sheet directly.');
  }
  const row = [name, servingG, unit, nums[0], nums[1] || 0, nums[2] || 0, nums[3] || 0];
  sheet('Foods').appendRow(row);
  reply(ctx, '✅ Saved for both of you:\n' + foodLine(foodFromRow(row)));
}

// ==========================================================================
// Meals
// ==========================================================================
function logMeal(ctx, text) {
  const parsed = parseMeal(text, loadFoods());
  if (!parsed.items.length) {
    return reply(ctx, unknownNote(parsed.unknown.length ? parsed.unknown : [text]));
  }
  const t = totals(parsed.items);
  const time = Utilities.formatDate(new Date(ctx.msg.date * 1000), tz(), 'HH:mm');
  const sh = sheet('Meals');
  sh.appendRow([ctx.day, time, ctx.user.id, mealName(parsed.items), itemsText(parsed.items),
    t.kcal, t.protein, t.carbs, t.fat, ctx.chatId, '', text]);
  const row = sh.getLastRow();
  const sent = reply(ctx, mealText(ctx.profile, parsed.items, parsed.unknown, ctx.day) +
    '\n\n<i>↩️ Reply to replace it, or reply “add …” to add more.</i>');
  if (sent) sh.getRange(row, 11).setValue(sent);
}

function handleReply(ctx) {
  const replied = ctx.msg.reply_to_message;
  if (!ctx.text) return;
  // Reply to your own photo, or to the bot's "what was it?" prompt
  const promptOwner = CacheService.getScriptCache().get(promptKey(ctx.chatId, replied.message_id));
  const fromId = replied.from ? replied.from.id : null;
  if ((replied.photo && fromId === ctx.user.id) || promptOwner === String(ctx.user.id)) {
    if (!requireProfile(ctx)) return;
    if (promptOwner) CacheService.getScriptCache().remove(promptKey(ctx.chatId, replied.message_id));
    return logMeal(ctx, ctx.text.replace(/^\+\s*/, ''));
  }
  if (!replied.from || !replied.from.is_bot) return;
  const meal = mealRows().filter(function (m) {
    return m.chat_id == ctx.chatId && m.bot_msg_id == replied.message_id;
  })[0];
  if (!meal || meal.user_id != ctx.user.id) return; // partner commenting — ignore
  if (!requireProfile(ctx)) return;

  const adding = /^(\+|add\b|plus\b|also\b)/i.test(ctx.text);
  const newText = ctx.text.replace(/^(\+|add|plus|also)\s*/i, '');
  const fullText = adding ? meal.typed + ', ' + newText : newText;
  const parsed = parseMeal(fullText, loadFoods());
  if (!parsed.items.length) return reply(ctx, unknownNote(parsed.unknown.length ? parsed.unknown : [newText]));

  const t = totals(parsed.items);
  sheet('Meals').getRange(meal.row, 4, 1, 6)
    .setValues([[mealName(parsed.items), itemsText(parsed.items), t.kcal, t.protein, t.carbs, t.fat]]);
  sheet('Meals').getRange(meal.row, 12).setValue(fullText);
  tg('editMessageText', {
    chat_id: ctx.chatId, message_id: replied.message_id, parse_mode: 'HTML',
    text: mealText(ctx.profile, parsed.items, parsed.unknown, meal.date) +
      '\n\n<i>✏️ Updated. Reply again to change it.</i>',
  });
  const s = dayStatus(ctx.profile, meal.date);
  reply(ctx, '✏️ ' + fmt(meal.kcal) + ' → <b>' + fmt(t.kcal) + ' kcal</b>. Today: ' + fmt(s.kcal) +
    ' / ' + fmt(s.allowance) + ' kcal');
}

// ==========================================================================
// Nightly summary (time-driven trigger)
// ==========================================================================
function dailySummary() {
  const day = dayOf(Date.now() / 1000);
  const chats = {};
  rowsOf('Chats').forEach(function (r) { chats[r.chat_id] = true; });
  Object.keys(chats).forEach(function (chatId) {
    const people = chatProfiles(chatId);
    if (!people.length) return;
    send(chatId, '🌙 <b>Daily summary — ' + prettyDay(day) + '</b>\n\n' + todayText(people, day, true));
  });
}

// ==========================================================================
// Nutrition maths
// ==========================================================================
function computeTargets(p) {
  const bmr = 10 * p.weight_kg + 6.25 * p.height_cm - 5 * p.age + (p.sex === 'male' ? 5 : -161);
  const tdee = bmr * ACTIVITY[p.activity];
  const kcal = Math.max(tdee - p.deficit, MIN_KCAL[p.sex] || 1200);
  const protein = 1.8 * p.weight_kg;
  const fat = (kcal * 0.25) / 9;
  const carbs = Math.max((kcal - protein * 4 - fat * 9) / 4, 0);
  return {
    tdee: Math.round(tdee), kcal: Math.round(kcal), protein: Math.round(protein),
    carbs: Math.round(carbs), fat: Math.round(fat),
  };
}

function dayStatus(p, day, meals) {
  meals = meals || mealRows();
  const eaten = { kcal: 0, protein: 0, carbs: 0, fat: 0 };
  meals.forEach(function (m) {
    if (m.user_id == p.user_id && m.date === day) {
      eaten.kcal += Number(m.kcal); eaten.protein += Number(m.protein);
      eaten.carbs += Number(m.carbs); eaten.fat += Number(m.fat);
    }
  });
  let exercise = 0;
  rowsOf('Exercise').forEach(function (r) {
    if (r.user_id == p.user_id && r.date === day) exercise += Number(r.kcal);
  });
  const allowance = Number(p.kcal) + exercise;
  return {
    kcal: eaten.kcal, protein: eaten.protein, carbs: eaten.carbs, fat: eaten.fat,
    exercise: exercise, allowance: allowance, left: allowance - eaten.kcal,
    deficit: Number(p.tdee) + exercise - eaten.kcal,
    calOk: eaten.kcal <= allowance,
    proteinOk: eaten.protein >= p.protein * PROTEIN_OK,
    carbsOk: eaten.carbs <= p.carbs * OVER_OK,
    fatOk: eaten.fat <= p.fat * OVER_OK,
  };
}

// ==========================================================================
// Meal text parser: numbers ("450 30 40 15", "200kcal 20p") or food names
// ==========================================================================
const NUMBER_WORDS = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, half: 0.5, quarter: 0.25 };
const UNIT_WORDS = ['bowl', 'plate', 'piece', 'pc', 'pcs', 'slice', 'cup', 'glass', 'can', 'scoop',
  'stick', 'serving', 'portion', 'handful', 'x', 'tbsp', 'tsp', 'tablespoon', 'teaspoon'];
const SPOON_G = { tbsp: 15, tablespoon: 15, tsp: 5, teaspoon: 5 };
const FILLER = ['of', 'was', 'were', 'is', 'only', 'about', 'around', 'approx', 'actually', 'like',
  'maybe', 'ish', 'i', 'had', 'some'];
const IGNORE_PREFIX = /^(less|little|light|lite|siew dai|kosong|no|without)\b/;
const EXTRA_PREFIX = /^(extra|add|plus|more)\s+/;
const N = '(\\d+(?:\\.\\d+)?)';
const KCAL_RE = new RegExp(N + '\\s*(?:kcal|cals?|calories)\\b');
const MACRO_RE = {
  protein: new RegExp(N + '\\s*g?\\s*(?:p|protein|prot)\\b'),
  carbs: new RegExp(N + '\\s*g?\\s*(?:c|carbs?)\\b'),
  fat: new RegExp(N + '\\s*g?\\s*(?:f|fats?)\\b'),
};
const MASS_RE = new RegExp(N + '\\s*(kg|g|gm|grams?|ml|l)\\b');
const ONLY_NUMBERS_RE = /^\d+(\.\d+)?(\s+\d+(\.\d+)?){0,3}$/;
const NAME_4_NUMBERS_RE = /^(.*[a-z].*?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)$/;

function parseMeal(text, foods) {
  const items = [], unknown = [];
  const flat = text.toLowerCase().replace(/[,\/|]/g, ' ').trim();
  if (ONLY_NUMBERS_RE.test(flat)) { // "450 30 40 15" or "450, 30, 40, 15"
    return { items: [numbersItem('Meal', flat.split(/\s+/))], unknown: [] };
  }
  text.split(/,|;|\n|\+|&|\band\b|\bwith\b/i).forEach(function (raw) {
    let part = raw.trim();
    if (!part) return;
    const low = part.toLowerCase();
    if (IGNORE_PREFIX.test(low)) return; // "less sugar", "no ice"
    part = low.replace(EXTRA_PREFIX, '');
    const item = parseItem(part, foods);
    if (item) items.push(item);
    else unknown.push(raw.trim());
  });
  return { items: items, unknown: unknown };
}

function numbersItem(name, nums) {
  nums = nums.map(Number);
  return {
    name: cap(name.trim()), qty: '', kcal: nums[0], protein: nums[1] || 0, carbs: nums[2] || 0,
    fat: nums[3] || 0,
  };
}

function parseItem(part, foods) {
  let text = part.toLowerCase().trim();
  if (ONLY_NUMBERS_RE.test(text)) return numbersItem('Meal', text.split(/\s+/));
  let m = text.match(NAME_4_NUMBERS_RE); // "chicken salad 450 30 20 25"
  if (m) return numbersItem(m[1], [m[2], m[3], m[4], m[5]]);

  m = text.match(KCAL_RE); // "protein bar 200kcal 20p 22c 7f"
  if (m) {
    let rest = text.replace(KCAL_RE, ' ');
    const macros = {};
    Object.keys(MACRO_RE).forEach(function (k) {
      const mm = rest.match(MACRO_RE[k]);
      macros[k] = mm ? Number(mm[1]) : 0;
      rest = rest.replace(MACRO_RE[k], ' ');
    });
    const name = cleanName(rest.replace(MASS_RE, ' '), true) || 'Food';
    return {
      name: cap(name), qty: '', kcal: Number(m[1]), protein: macros.protein, carbs: macros.carbs,
      fat: macros.fat,
    };
  }

  let grams = null, count = null, qty = '';
  m = text.match(MASS_RE);
  if (m) {
    const v = Number(m[1]);
    const isVol = m[2] === 'ml' || m[2] === 'l';
    grams = m[2] === 'kg' || m[2] === 'l' ? v * 1000 : v;
    qty = grams + (isVol ? 'ml' : 'g');
    text = text.replace(MASS_RE, ' ').trim();
  } else if ((m = text.match(/^(\d\/\d|\d+(?:\.\d+)?)\s*(?:x\b|×)?\s*/))) {
    count = fraction(m[1]);
    text = text.slice(m[0].length);
  } else if ((m = text.match(/\s*(?:x|×)\s*(\d+(?:\.\d+)?)$/))) {
    count = Number(m[1]);
    text = text.slice(0, m.index);
  } else if ((m = text.match(/\s(\d\/\d|\d+(?:\.\d+)?)\s*([a-z]*)$/)) &&
      (!m[2] || UNIT_WORDS.indexOf(normalize(m[2])) >= 0)) {
    count = fraction(m[1]); // "rice 2 bowls", "satay 5"
    text = text.slice(0, m.index);
  } else {
    const w = text.split(' ');
    if (NUMBER_WORDS[w[0]] && w.length > 1) {
      count = NUMBER_WORDS[w[0]];
      text = w.slice(1).join(' ');
    }
  }
  const firstWord = text.trim().split(/\s+/)[0];
  const food = matchFood(cleanName(text), foods);
  if (!food) return null;

  let factor;
  if (grams !== null && food.serving_g) {
    factor = grams / food.serving_g;
  } else {
    count = count || 1;
    if (SPOON_G[firstWord] && food.serving_g && firstWord !== food.unit) {
      factor = (count * SPOON_G[firstWord]) / food.serving_g;
      qty = count + ' ' + firstWord;
    } else {
      factor = count;
      let unit = food.unit;
      if (count > 1 && /^[a-z]+$/.test(unit) && !/s$/.test(unit)) unit += /(ch|sh)$/.test(unit) ? 'es' : 's';
      qty = count + ' ' + unit;
    }
  }
  return {
    name: cap(food.name), qty: qty, kcal: round1(food.kcal * factor),
    protein: round1(food.protein * factor), carbs: round1(food.carbs * factor),
    fat: round1(food.fat * factor),
  };
}

function matchFood(text, foods) {
  const t = normalize(text);
  if (!t) return null;
  let best = null, bestLen = 0, bestRatio = 0, fuzzy = null;
  for (let i = 0; i < foods.length; i++) {
    const f = foods[i];
    for (let j = 0; j < f.aliases.length; j++) {
      const a = f.aliases[j];
      if (a === t) return f;
      if ((' ' + t + ' ').indexOf(' ' + a + ' ') >= 0 && a.length > bestLen) {
        best = f; bestLen = a.length;
      }
      const r = similarity(t, a);
      if (r > bestRatio) { bestRatio = r; fuzzy = f; }
    }
  }
  if (bestRatio >= 0.85) return fuzzy; // typo of a full name ("chiken rice")
  return best; // longest name inside the text ("grilled salmon" → salmon)
}

function loadFoods() {
  const sh = sheet('Foods');
  const n = sh.getLastRow() - 1;
  if (n < 1) return [];
  // Later rows win, so foods added with /addfood override built-in ones with the same name
  return sh.getRange(2, 1, n, 7).getValues().filter(function (r) { return r[0]; })
    .map(foodFromRow).reverse();
}

function foodFromRow(r) {
  const names = String(r[0]).split('|').map(function (s) { return s.trim(); }).filter(String);
  return {
    name: names[0], aliases: names.map(normalize), serving_g: Number(r[1]) || 0,
    unit: String(r[2] || 'serving'), kcal: Number(r[3]) || 0, protein: Number(r[4]) || 0,
    carbs: Number(r[5]) || 0, fat: Number(r[6]) || 0,
  };
}

function normalize(text) {
  return String(text).toLowerCase().replace(/-/g, ' ').replace(/[^\w\s.\/]/g, ' ')
    .split(/\s+/).filter(String).map(function (w) {
      return w.length > 3 && /s$/.test(w) && !/ss$/.test(w) ? w.slice(0, -1) : w;
    }).join(' ');
}

function cleanName(text, keepUnits) {
  return text.trim().replace(/^[ ,.~]+|[ ,.~]+$/g, '').split(/\s+/).filter(function (w) {
    return w && FILLER.indexOf(w) < 0 && (keepUnits || UNIT_WORDS.indexOf(normalize(w)) < 0);
  }).join(' ');
}

function similarity(a, b) {
  if (Math.abs(a.length - b.length) > 3) return 0;
  const d = [];
  for (let i = 0; i <= a.length; i++) d[i] = [i];
  for (let j = 0; j <= b.length; j++) d[0][j] = j;
  for (let i = 1; i <= a.length; i++) {
    for (let j = 1; j <= b.length; j++) {
      d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1,
        d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    }
  }
  return 1 - d[a.length][b.length] / Math.max(a.length, b.length, 1);
}

function fraction(s) {
  if (s.indexOf('/') >= 0) {
    const p = s.split('/');
    return Number(p[0]) / Number(p[1]);
  }
  return Number(s);
}

function totals(items) {
  const t = { kcal: 0, protein: 0, carbs: 0, fat: 0 };
  items.forEach(function (i) {
    t.kcal += i.kcal; t.protein += i.protein; t.carbs += i.carbs; t.fat += i.fat;
  });
  Object.keys(t).forEach(function (k) { t[k] = round1(t[k]); });
  return t;
}

function mealName(items) {
  const names = items.map(function (i) { return i.name; });
  return names.slice(0, 3).join(', ') + (names.length > 3 ? ' +' + (names.length - 3) : '');
}

function itemsText(items) {
  return items.map(function (i) {
    return i.name + (i.qty ? ' (' + i.qty + ')' : '') + ' ' + Math.round(i.kcal);
  }).join('; ');
}

// ==========================================================================
// Message text
// ==========================================================================
function mealText(p, items, unknown, day) {
  const t = totals(items);
  const lines = ['🍽 <b>' + esc(mealName(items)) + '</b> — ' + esc(p.name)];
  if (items.length > 1 || items[0].qty) {
    items.forEach(function (i) {
      lines.push('• ' + esc(i.name) + (i.qty ? ' (' + esc(i.qty) + ')' : '') + ' — <b>' +
        fmt(i.kcal) + ' kcal</b> <i>P' + fmt(i.protein) + ' C' + fmt(i.carbs) + ' F' + fmt(i.fat) + '</i>');
    });
  }
  lines.push('<b>Meal: ' + fmt(t.kcal) + ' kcal</b> · P ' + fmt(t.protein) + 'g · C ' +
    fmt(t.carbs) + 'g · F ' + fmt(t.fat) + 'g');
  if (unknown.length) lines.push(unknownNote(unknown));
  lines.push('', '<b>Today</b>', statusBlock(p, dayStatus(p, day)));
  return lines.join('\n');
}

function unknownNote(unknown) {
  return '❓ Not counted: ' + unknown.map(function (u) { return '“' + esc(u) + '”'; }).join(', ') +
    '. Reply with numbers instead, e.g. <i>' + esc(unknown[0]) + ' 250kcal</i>, or save it with /addfood.';
}

function statusBlock(p, s) {
  const mark = function (ok) { return ok ? '✅' : '⚠️'; };
  const left = s.left >= 0 ? fmt(s.left) + ' left' : '<b>' + fmt(-s.left) + ' over</b>';
  const ex = s.exercise ? ' (incl. +' + fmt(s.exercise) + ' exercise)' : '';
  const lines = [
    mark(s.calOk) + ' Calories ' + fmt(s.kcal) + ' / ' + fmt(s.allowance) + ex + ' — ' + left,
    mark(s.proteinOk) + ' Protein ' + fmt(s.protein) + ' / ' + p.protein + 'g (min)',
    mark(s.carbsOk) + ' Carbs ' + fmt(s.carbs) + ' / ' + p.carbs + 'g',
    mark(s.fatOk) + ' Fat ' + fmt(s.fat) + ' / ' + p.fat + 'g',
  ];
  if (p.deficit > 0) lines.push('Deficit so far: ' + fmt(s.deficit) + ' kcal (goal ' + fmt(p.deficit) + ')');
  return lines.join('\n');
}

function todayText(people, day, verdict) {
  const meals = mealRows();
  return people.map(function (p) {
    const mine = meals.filter(function (m) { return m.user_id == p.user_id && m.date === day; });
    const s = dayStatus(p, day, meals);
    let head = '👤 <b>' + esc(p.name) + '</b>';
    if (verdict) {
      if (!mine.length) head += ' — no meals logged';
      else {
        const macrosOk = s.proteinOk && s.carbsOk && s.fatOk;
        const defOk = p.deficit > 0 ? s.deficit >= p.deficit * 0.9 && s.calOk : s.calOk;
        head += ' — ' + (p.deficit > 0 ? 'deficit ' + fmt(s.deficit) + ' kcal ' : 'calories ') +
          (defOk ? '✅' : '❌') + ' · macros ' + (macrosOk ? '✅' : '⚠️');
      }
    }
    const lines = [head];
    mine.forEach(function (m) {
      lines.push('  ' + m.time + ' ' + esc(m.name) + ' — ' + fmt(m.kcal) + ' kcal');
    });
    lines.push(statusBlock(p, s));
    return lines.join('\n');
  }).join('\n\n');
}

function profileText(p) {
  const goal = p.deficit > 0 ? 'Deficit ' + p.deficit + ' kcal/day (≈ ' +
    (p.deficit * 7 / KCAL_PER_KG_FAT).toFixed(2) + ' kg/week)'
    : p.deficit < 0 ? 'Surplus ' + -p.deficit + ' kcal/day' : 'Maintain';
  return '👤 <b>' + esc(p.name) + '</b>\n' + cap(p.sex) + ', ' + p.age + 'y, ' + p.height_cm + ' cm, ' +
    p.weight_kg + ' kg\nActivity: ' + ACTIVITY_LABEL[p.activity] + '\nMaintenance (TDEE): ' +
    fmt(p.tdee) + ' kcal\n' + goal + '\n\n🎯 <b>Daily targets' + (isTrue(p.custom) ? ' (custom)' : '') +
    '</b>\nCalories: ' + fmt(p.kcal) + ' kcal\nProtein: ' + p.protein + ' g · Carbs: ' + p.carbs +
    ' g · Fat: ' + p.fat + ' g';
}

function foodLine(f) {
  return '<b>' + esc(f.name) + '</b>: 1 ' + esc(f.unit) +
    (f.serving_g && !/^\d/.test(f.unit) ? ' (~' + f.serving_g + 'g)' : '') + ' = ' + fmt(f.kcal) +
    ' kcal · P' + f.protein + ' C' + f.carbs + ' F' + f.fat;
}

// ==========================================================================
// Sheet helpers
// ==========================================================================
function sheet(name) {
  return SpreadsheetApp.getActive().getSheetByName(name);
}

function rowsOf(name) {
  const values = sheet(name).getDataRange().getValues();
  const head = HEADERS[name];
  return values.slice(1).map(function (r, i) {
    const o = { row: i + 2 };
    head.forEach(function (h, j) {
      let v = r[j];
      if (v instanceof Date) v = Utilities.formatDate(v, tz(), h === 'time' ? 'HH:mm' : 'yyyy-MM-dd');
      o[h] = v;
    });
    return o;
  });
}

function mealRows() {
  return rowsOf('Meals');
}

function getProfile(userId) {
  return rowsOf('Profiles').filter(function (r) { return r.user_id == userId; })[0] || null;
}

function countProfiles() {
  return rowsOf('Profiles').filter(function (r) { return r.user_id; }).length;
}

function saveProfile(p) {
  const values = HEADERS.Profiles.map(function (h) { return h === 'custom' ? isTrue(p[h]) : p[h]; });
  const existing = getProfile(p.user_id);
  if (existing) sheet('Profiles').getRange(existing.row, 1, 1, values.length).setValues([values]);
  else sheet('Profiles').appendRow(values);
}

function addChatMember(chatId, userId) {
  const exists = rowsOf('Chats').some(function (r) { return r.chat_id == chatId && r.user_id == userId; });
  if (!exists) sheet('Chats').appendRow([chatId, userId]);
}

function chatProfiles(chatId) {
  const ids = rowsOf('Chats').filter(function (r) { return r.chat_id == chatId; })
    .map(function (r) { return String(r.user_id); });
  return rowsOf('Profiles').filter(function (p) { return ids.indexOf(String(p.user_id)) >= 0; });
}

// ==========================================================================
// Telegram + misc helpers
// ==========================================================================
function tg(method, payload) {
  const res = UrlFetchApp.fetch('https://api.telegram.org/bot' + BOT_TOKEN + '/' + method, {
    method: 'post', contentType: 'application/json', payload: JSON.stringify(payload),
    muteHttpExceptions: true,
  });
  const body = JSON.parse(res.getContentText());
  if (!body.ok) console.error(method + ' failed: ' + res.getContentText());
  return body;
}

function send(chatId, text, replyTo) {
  const payload = { chat_id: chatId, text: text, parse_mode: 'HTML' };
  if (replyTo) payload.reply_parameters = { message_id: replyTo, allow_sending_without_reply: true };
  const res = tg('sendMessage', payload);
  return res.ok ? res.result.message_id : null;
}

function reply(ctx, text) {
  return send(ctx.chatId, text, ctx.isPrivate ? null : ctx.msg.message_id);
}

function tz() {
  return Session.getScriptTimeZone();
}

function dayOf(unixSeconds) {
  return Utilities.formatDate(new Date(unixSeconds * 1000), tz(), 'yyyy-MM-dd');
}

function parseDay(day) {
  return new Date(day + 'T12:00:00Z');
}

function prettyDay(day) {
  return Utilities.formatDate(parseDay(day), tz(), 'EEE d MMM');
}

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function fmt(n) {
  return Math.round(Number(n)).toLocaleString('en-US');
}

function round1(n) {
  return Math.round(n * 10) / 10;
}

function cap(s) {
  s = String(s);
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function isTrue(v) {
  return v === true || v === 'TRUE' || v === 'true';
}

// ==========================================================================
// Built-in foods (copied into the Foods tab by setup — edit them there)
// [names, serving grams, unit, kcal, protein, carbs, fat] per serving
// ==========================================================================
const BUILTIN_FOODS = [
  ["white rice|rice|steamed rice", 200, "bowl", 260, 5.4, 56, 0.6],
  ["brown rice", 200, "bowl", 224, 5, 46, 1.8],
  ["white bread|bread|toast", 30, "slice", 80, 2.7, 15, 1],
  ["wholemeal bread|wholemeal toast|whole wheat bread|wholegrain bread", 35, "slice", 85, 4, 14, 1.2],
  ["oats|oatmeal|porridge oats|rolled oats", 40, "serving", 152, 5.3, 27, 2.7],
  ["pasta|spaghetti|penne", 200, "plate", 316, 11.6, 61, 1.8],
  ["egg noodles|noodles|mee", 200, "serving", 276, 9, 50, 4.2],
  ["bee hoon|rice noodles|vermicelli|kway teow|pho noodles", 200, "serving", 218, 3.6, 48, 0.4],
  ["potato|potatoes", 150, "medium", 130, 2.6, 30, 0.2],
  ["sweet potato", 150, "medium", 129, 2.4, 30, 0.2],
  ["tortilla|wrap", 60, "wrap", 180, 5, 30, 4.5],
  ["granola", 50, "serving", 230, 5, 32, 9],
  ["cereal|cornflakes", 30, "serving", 113, 2, 25, 0.3],
  ["naan", 90, "piece", 260, 8, 45, 5],
  ["chapati|roti", 40, "piece", 120, 3, 18, 3.7],
  ["bagel", 100, "bagel", 270, 10, 53, 1.5],
  ["croissant", 60, "piece", 245, 5, 27, 13],
  ["chicken breast|chicken|grilled chicken", 120, "serving", 198, 37, 0, 4.3],
  ["chicken thigh", 120, "serving", 250, 31, 0, 13],
  ["egg|eggs|boiled egg|fried egg|scrambled egg|soft boiled egg", 50, "egg", 72, 6.3, 0.4, 4.8],
  ["egg white", 33, "egg white", 17, 3.6, 0.2, 0],
  ["salmon", 120, "fillet", 247, 26, 0, 14.4],
  ["tuna|canned tuna", 100, "can", 116, 26, 0, 0.8],
  ["white fish|fish|cod|dory|sea bass", 120, "fillet", 126, 27.6, 0, 1.1],
  ["prawn|prawns|shrimp", 100, "serving", 99, 24, 0.2, 0.3],
  ["steak|beef", 150, "steak", 330, 40, 0, 18],
  ["minced beef|ground beef", 100, "serving", 250, 26, 0, 15],
  ["pork|pork loin|pork chop", 120, "serving", 290, 32, 0, 17],
  ["pork belly", 100, "serving", 518, 9, 0, 53],
  ["tofu|firm tofu|taukwa", 100, "block", 144, 17, 3, 9],
  ["silken tofu|soft tofu", 100, "serving", 55, 5, 2, 3],
  ["tempeh", 100, "serving", 192, 20, 8, 11],
  ["greek yogurt|greek yoghurt", 170, "cup", 100, 17, 6, 0.7],
  ["yogurt|yoghurt", 150, "cup", 92, 5, 7, 5],
  ["milk|full cream milk|whole milk", 250, "glass", 155, 8, 12, 8],
  ["low fat milk|skim milk|skimmed milk|hilo milk", 250, "glass", 105, 8.5, 12.5, 2.5],
  ["oat milk", 250, "glass", 120, 1, 16, 5],
  ["soy milk|soya milk|soya bean milk", 250, "glass", 80, 7, 3, 4],
  ["whey|protein shake|whey protein|protein powder", 30, "scoop", 120, 24, 3, 1.5],
  ["cheese|cheddar", 20, "slice", 80, 5, 0.3, 6.6],
  ["sausage|hotdog", 50, "sausage", 150, 6, 2, 13],
  ["ham", 15, "slice", 22, 3, 0.2, 0.8],
  ["bacon", 10, "slice", 45, 3.5, 0, 3.5],
  ["luncheon meat|spam", 30, "slice", 95, 4, 1, 8.5],
  ["banana", 120, "banana", 105, 1.3, 27, 0.4],
  ["apple", 180, "apple", 95, 0.5, 25, 0.3],
  ["orange", 150, "orange", 70, 1.4, 18, 0.2],
  ["grapes", 100, "serving", 69, 0.7, 18, 0.2],
  ["strawberries|strawberry", 100, "serving", 32, 0.7, 7.7, 0.3],
  ["blueberries|blueberry|berries", 100, "serving", 57, 0.7, 14.5, 0.3],
  ["mango", 200, "mango", 120, 1.6, 30, 0.8],
  ["watermelon", 200, "slice", 60, 1.2, 15, 0.3],
  ["papaya", 150, "serving", 65, 0.7, 16, 0.4],
  ["pear", 180, "pear", 100, 0.6, 27, 0.2],
  ["avocado", 200, "avocado", 320, 4, 17, 29],
  ["salad|green salad|mixed greens", 150, "bowl", 120, 2, 8, 9],
  ["vegetables|veg|veggies|mixed vegetables", 100, "serving", 25, 1.5, 4.5, 0.2],
  ["stir fried vegetables|fried vegetables|stir fry veg", 150, "serving", 120, 3, 8, 8],
  ["broccoli", 100, "serving", 35, 2.4, 7, 0.4],
  ["spinach", 100, "serving", 23, 3, 3.6, 0.3],
  ["kai lan|bok choy|chye sim|choy sum|leafy greens", 100, "serving", 20, 1.5, 3, 0.2],
  ["corn", 100, "cob", 96, 3.4, 21, 1.5],
  ["hummus", 30, "tbsp x2", 50, 2.4, 4.3, 2.9],
  ["olive oil|oil", 14, "tbsp", 119, 0, 0, 13.5],
  ["butter", 10, "pat", 72, 0.1, 0, 8.1],
  ["peanut butter", 16, "tbsp", 94, 3.5, 3.5, 8],
  ["almonds", 28, "handful", 164, 6, 6, 14],
  ["nuts|mixed nuts|peanuts|cashews", 30, "handful", 180, 5, 6, 16],
  ["chocolate", 25, "serving", 135, 2, 15, 8],
  ["chips|crisps|potato chips", 30, "pack", 160, 2, 15, 10],
  ["cookie|biscuit", 15, "cookie", 70, 1, 10, 3],
  ["ice cream", 70, "scoop", 145, 2.5, 17, 7.5],
  ["cake", 80, "slice", 300, 4, 40, 14],
  ["protein bar", 60, "bar", 210, 20, 22, 7],
  ["sugar", 4, "tsp", 16, 0, 4, 0],
  ["honey", 21, "tbsp", 64, 0, 17, 0],
  ["curry puff", 70, "piece", 250, 5, 26, 14],
  ["coke|cola|soft drink|soda", 330, "can", 140, 0, 35, 0],
  ["coke zero|diet coke|pepsi max|zero sugar soda", 330, "can", 1, 0, 0, 0],
  ["orange juice|juice", 250, "glass", 112, 1.7, 26, 0.5],
  ["beer", 330, "can", 150, 1.6, 13, 0],
  ["wine|red wine|white wine", 150, "glass", 125, 0, 4, 0],
  ["kopi|kopi peng|kopi siew dai", 200, "cup", 110, 2, 18, 3],
  ["teh|teh peng|teh siew dai", 200, "cup", 110, 2, 18, 3],
  ["kopi c|kopi c peng", 200, "cup", 90, 2, 14, 2.5],
  ["teh c|teh c peng", 200, "cup", 90, 2, 14, 2.5],
  ["kopi o|kopi o peng", 200, "cup", 60, 0, 15, 0],
  ["teh o|teh o peng|teh o ice", 200, "cup", 60, 0, 15, 0],
  ["kopi c kosong", 200, "cup", 45, 2, 3, 2.5],
  ["teh c kosong", 200, "cup", 45, 2, 3, 2.5],
  ["kopi o kosong|black coffee|americano|coffee|long black|espresso", 200, "cup", 5, 0.3, 0, 0],
  ["teh o kosong|tea|green tea|chinese tea", 200, "cup", 2, 0, 0.5, 0],
  ["latte|flat white", 350, "cup", 190, 10, 15, 10],
  ["cappuccino", 250, "cup", 130, 7, 10, 7],
  ["bubble tea|boba|milk tea", 500, "cup", 300, 2, 55, 8],
  ["milo", 250, "cup", 180, 6, 27, 5],
  ["teh tarik", 250, "cup", 150, 3, 24, 4.5],
  ["chicken rice|steamed chicken rice|roast chicken rice|hainanese chicken rice", 380, "plate", 607, 25, 75, 23],
  ["nasi lemak", 350, "plate", 650, 20, 70, 32],
  ["char kway teow|char kuay teow|ckt", 380, "plate", 744, 23, 76, 38],
  ["laksa", 600, "bowl", 590, 23, 58, 30],
  ["hokkien mee|hokkien prawn mee", 400, "plate", 522, 18, 70, 19],
  ["fishball noodles|fishball noodle|fishball mee", 450, "bowl", 360, 18, 55, 6],
  ["wanton mee|wonton noodles|wanton noodles", 350, "plate", 410, 15, 58, 13],
  ["bak chor mee|minced meat noodles", 350, "bowl", 510, 26, 55, 20],
  ["fish soup", 500, "bowl", 250, 30, 8, 10],
  ["fish soup bee hoon|fish bee hoon|sliced fish bee hoon", 600, "bowl", 350, 28, 40, 8],
  ["yong tau foo|ytf", 500, "bowl", 450, 25, 50, 15],
  ["economic rice|cai fan|mixed rice|cai png", 450, "plate", 650, 25, 80, 25],
  ["mee goreng", 400, "plate", 660, 16, 80, 30],
  ["mee rebus", 550, "bowl", 570, 20, 82, 18],
  ["mee siam", 500, "plate", 520, 16, 75, 17],
  ["prata|roti prata|plain prata", 80, "piece", 210, 4, 25, 10],
  ["egg prata", 110, "piece", 280, 8, 26, 15],
  ["satay|chicken satay", 25, "stick", 45, 4, 1.5, 2.5],
  ["satay sauce|peanut sauce", 30, "serving", 90, 3, 6, 6],
  ["xiao long bao|dumpling|dumplings|gyoza", 25, "piece", 45, 2, 4, 2.3],
  ["siew mai|siu mai", 30, "piece", 55, 3, 3, 3.5],
  ["bao|char siew bao|pau", 80, "bun", 200, 7, 30, 6],
  ["kaya toast", 80, "set", 300, 5, 34, 15],
  ["popiah", 150, "roll", 190, 6, 30, 5],
  ["chee cheong fun|chee cheong fun", 250, "plate", 300, 6, 55, 6],
  ["carrot cake|chai tow kway|fried carrot cake", 300, "plate", 524, 12, 58, 28],
  ["duck rice", 400, "plate", 670, 30, 80, 25],
  ["char siew rice|char siu rice", 350, "plate", 605, 23, 91, 16],
  ["chicken briyani|briyani|biryani", 450, "plate", 800, 35, 95, 30],
  ["ban mian|mee hoon kway", 550, "bowl", 475, 22, 55, 17],
  ["fried rice|egg fried rice|nasi goreng", 350, "plate", 600, 16, 85, 22],
  ["sushi|nigiri", 35, "piece", 55, 3, 9, 0.5],
  ["maki|sushi roll", 180, "roll (6 pcs)", 250, 8, 45, 4],
  ["pizza", 110, "slice", 285, 12, 36, 10],
  ["burger|big mac", 220, "burger", 550, 25, 46, 30],
  ["cheeseburger", 120, "burger", 300, 15, 33, 13],
  ["chicken burger|mcspicy|mcchicken", 200, "burger", 480, 22, 46, 23],
  ["fries|french fries", 117, "medium", 365, 4, 48, 17],
  ["fried chicken", 130, "piece", 360, 28, 12, 22],
  ["sandwich", 200, "sandwich", 350, 20, 40, 12],
  ["ramen", 600, "bowl", 600, 25, 75, 22],
  ["pho", 600, "bowl", 450, 30, 55, 10],
  ["curry chicken|chicken curry", 250, "bowl", 450, 30, 10, 32],
  ["steamed fish", 150, "serving", 180, 30, 2, 6],
  ["soup|clear soup", 250, "bowl", 60, 4, 5, 2],
  ["dal|dhal", 200, "bowl", 230, 12, 30, 7],
];
