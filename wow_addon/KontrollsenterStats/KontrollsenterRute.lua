-- Kontrollsenter: rute ved siden av karakterpanelet (C) – hvilke stats du bør satse på for spec-en din, hva du har
-- nå og hva som er et godt mål på levelen din. Virker i Classic Era, WoW Forever og Anniversary (TBC-ratings
-- oppdages automatisk). /ks rute slår ruten av/på.
local ADDON = ...

-- stat-nøkler: str agi sta int spi ap rap crit scrit hit shit sp heal def armor mp5 exp haste weapon
local NAME = {
  str = "Strength", agi = "Agility", sta = "Stamina", int = "Intellect", spi = "Spirit", ap = "Attack Power",
  rap = "Ranged AP", crit = "Crit", scrit = "Spell crit", hit = "Hit", shit = "Spell hit", sp = "Spell Power",
  heal = "Healing", def = "Defense", armor = "Armor", mp5 = "Mana/5 sek", exp = "Expertise", haste = "Haste",
  weapon = "Våpenferdighet",
}
local BASEI = { str = 1, agi = 2, sta = 3, int = 4, spi = 5 }

-- [klasse] = { {spec, prioritet, forklaring, rolle}, … } i samme rekkefølge som talenttrærne
local PRIO = {
  WARRIOR = { { "Arms", { "hit", "str", "crit", "agi", "sta" }, "To-hånds: Hit først, så Strength og Crit.", "dps" },
              { "Fury", { "hit", "str", "crit", "agi", "sta" }, "To våpen: Hit er viktigst, så Strength og Crit.", "dps" },
              { "Protection", { "def", "sta", "armor", "hit", "str" }, "Tank: Defense, Stamina og Armor.", "tank" } },
  PALADIN = { { "Holy", { "heal", "int", "mp5", "scrit", "sta" }, "Healer: Healing og Intellect.", "heal" },
              { "Protection", { "sta", "def", "sp", "armor", "int" }, "Tank: Stamina, Defense og Spell Power.", "tank" },
              { "Retribution", { "str", "hit", "crit", "agi", "int", "sta" }, "Skade: Strength, Hit og Crit – litt Intellect for mana.", "dps" } },
  HUNTER = { { "Beast Mastery", { "agi", "hit", "crit", "rap", "int", "sta" }, "Agility først, så Hit og Crit.", "dps" },
             { "Marksmanship", { "agi", "hit", "crit", "rap", "int", "sta" }, "Agility først, så Hit og Crit.", "dps" },
             { "Survival", { "agi", "hit", "crit", "rap", "int", "sta" }, "Agility gir mest, så Hit og Crit.", "dps" } },
  ROGUE = { { "Assassination", { "hit", "agi", "crit", "ap", "sta" }, "Hit, så Agility og Crit.", "dps" },
            { "Combat", { "hit", "agi", "crit", "weapon", "ap", "sta" }, "Hit, Agility, Crit og våpenferdighet.", "dps" },
            { "Subtlety", { "hit", "agi", "crit", "ap", "sta" }, "Hit, Agility og Crit.", "dps" } },
  PRIEST = { { "Discipline", { "heal", "int", "spi", "mp5", "sta" }, "Healer: Healing, Intellect og Spirit.", "heal" },
             { "Holy", { "heal", "spi", "int", "mp5", "sta" }, "Healer: Healing og Spirit.", "heal" },
             { "Shadow", { "shit", "sp", "int", "sta", "scrit" }, "Skade: Spell hit, Spell Power og Intellect.", "dps" } },
  SHAMAN = { { "Elemental", { "shit", "sp", "scrit", "int", "mp5" }, "Spell hit, Spell Power og Crit.", "dps" },
             { "Enhancement", { "hit", "str", "crit", "agi", "ap", "int" }, "Hit, Strength og Crit.", "dps" },
             { "Restoration", { "heal", "mp5", "int", "scrit", "sta" }, "Healer: Healing og mana per 5 sek.", "heal" } },
  MAGE = { { "Arcane", { "shit", "sp", "int", "scrit", "spi" }, "Spell hit, Spell Power og Intellect.", "dps" },
           { "Fire", { "shit", "sp", "scrit", "int", "sta" }, "Spell hit, Spell Power og Crit.", "dps" },
           { "Frost", { "shit", "sp", "int", "scrit", "sta" }, "Spell hit, Spell Power og Intellect.", "dps" } },
  WARLOCK = { { "Affliction", { "shit", "sp", "sta", "int", "spi" }, "Spell hit, Spell Power og Stamina.", "dps" },
              { "Demonology", { "shit", "sp", "sta", "int" }, "Spell hit, Spell Power og Stamina.", "dps" },
              { "Destruction", { "shit", "sp", "scrit", "int", "sta" }, "Spell hit, Spell Power og Crit.", "dps" } },
  DRUID = { { "Balance", { "shit", "sp", "scrit", "int", "mp5" }, "Spell hit, Spell Power og Crit.", "dps" },
            { "Feral Combat", { "str", "agi", "hit", "crit", "sta" }, "Katt: Strength/Agility, Hit og Crit.", "dps" },
            { "Restoration", { "heal", "int", "spi", "mp5", "sta" }, "Healer: Healing, Intellect og Spirit.", "heal" } },
}
-- TBC (Anniversary): ratings – Expertise og Haste kommer inn
local TBC = {
  WARRIOR = { [1] = { "hit", "exp", "str", "crit", "haste", "agi" }, [2] = { "hit", "exp", "str", "crit", "haste", "agi" } },
  PALADIN = { [3] = { "hit", "exp", "str", "crit", "ap", "haste" } },
  HUNTER = { [1] = { "agi", "hit", "crit", "rap", "haste", "int" }, [2] = { "agi", "hit", "crit", "rap", "haste", "int" },
             [3] = { "agi", "hit", "crit", "rap", "haste", "int" } },
  ROGUE = { [1] = { "hit", "exp", "agi", "haste", "crit", "ap" }, [2] = { "hit", "exp", "agi", "haste", "crit", "ap" },
            [3] = { "hit", "exp", "agi", "haste", "crit", "ap" } },
  PRIEST = { [3] = { "shit", "sp", "haste", "scrit", "int" } },
  SHAMAN = { [1] = { "shit", "sp", "scrit", "haste", "int" }, [2] = { "hit", "exp", "ap", "str", "crit", "haste", "agi" } },
  MAGE = { [1] = { "shit", "sp", "haste", "int", "scrit" }, [2] = { "shit", "sp", "scrit", "haste", "int" },
           [3] = { "shit", "sp", "scrit", "haste", "int" } },
  WARLOCK = { [1] = { "shit", "sp", "haste", "scrit", "sta" }, [2] = { "shit", "sp", "haste", "scrit", "sta" },
              [3] = { "shit", "sp", "scrit", "haste", "sta" } },
  DRUID = { [1] = { "shit", "sp", "scrit", "haste", "int" }, [2] = { "agi", "str", "hit", "exp", "crit", "haste" } },
}
local LEVELING = {
  WARRIOR = { "str", "sta", "crit", "agi" }, PALADIN = { "str", "sta", "crit", "int" }, HUNTER = { "agi", "sta", "int", "crit" },
  ROGUE = { "agi", "sta", "crit", "str" }, PRIEST = { "int", "spi", "sta", "sp" }, SHAMAN = { "str", "int", "sta", "crit" },
  MAGE = { "int", "spi", "sta", "sp" }, WARLOCK = { "sta", "spi", "int", "sp" }, DRUID = { "str", "agi", "int", "sta" },
}

local function num(v) return type(v) == "number" and v or nil end
local function ratings() return GetCombatRatingBonus ~= nil and CR_HIT_MELEE ~= nil end
local function maxLevel()
  if GetMaxPlayerLevel then local m = GetMaxPlayerLevel(); if num(m) and m > 0 then return m end end
  return ratings() and 70 or 60
end

-- verdien nå: (verdi, tekst)
local function value(k)
  if BASEI[k] then local _, eff = UnitStat("player", BASEI[k]); return eff, tostring(eff or "–") end
  local v
  if k == "ap" and UnitAttackPower then local b, p, n = UnitAttackPower("player"); v = b and (b + (p or 0) + (n or 0))
  elseif k == "rap" and UnitRangedAttackPower then local b, p, n = UnitRangedAttackPower("player"); v = b and (b + (p or 0) + (n or 0))
  elseif k == "crit" and GetCritChance then v = num(GetCritChance()); return v, v and string.format("%.1f %%", v) or "–"
  elseif k == "scrit" and GetSpellCritChance then v = num(GetSpellCritChance(2)); return v, v and string.format("%.1f %%", v) or "–"
  elseif k == "hit" then
    v = (GetHitModifier and num(GetHitModifier())) or 0
    if ratings() then v = v + (GetCombatRatingBonus(CR_HIT_MELEE) or 0) end
    return v, string.format("%.1f %%", v)
  elseif k == "shit" then
    v = (GetSpellHitModifier and num(GetSpellHitModifier())) or 0
    if ratings() and CR_HIT_SPELL then v = v + (GetCombatRatingBonus(CR_HIT_SPELL) or 0) end
    return v, string.format("%.1f %%", v)
  elseif k == "haste" and ratings() and CR_HASTE_MELEE then v = GetCombatRatingBonus(CR_HASTE_MELEE) or 0; return v, string.format("%.1f %%", v)
  elseif k == "exp" and GetExpertise then v = num(GetExpertise())
  elseif k == "sp" and GetSpellBonusDamage then v = 0; for s = 2, 7 do v = math.max(v, GetSpellBonusDamage(s) or 0) end
  elseif k == "heal" and GetSpellBonusHealing then v = num(GetSpellBonusHealing())
  elseif k == "def" and UnitDefense then local b, m = UnitDefense("player"); v = b and (b + (m or 0))
  elseif k == "armor" then local _, e = UnitArmor("player"); v = e
  end
  return v, v and tostring(math.floor(v + 0.5)) or "–"
end

-- mål på denne levelen: (tall eller nil, tekst)
local function target(k, lvl, main, role)
  local maxl = maxLevel()
  if BASEI[k] and (k == main or k == "sta") and lvl < maxl then
    local base = UnitStat("player", BASEI[k])
    if num(base) then
      local t = base + math.floor(lvl * (k == "sta" and 0.8 or 1.0) + 0.5)    -- rettesnor: godt grønt levelingutstyr
      return t, "mål ≈ " .. t
    end
  end
  if lvl >= maxl then
    if k == "hit" and role == "dps" then local t = ratings() and 9 or 6; return t, "mål " .. t .. " %" end
    if k == "shit" then local t = ratings() and 16 or 16; return t, "mål " .. t .. " % (minus talenter)" end
    if k == "def" and role == "tank" then local t = ratings() and 490 or 440; return t, "mål " .. t end
    if k == "exp" then return 26, "mål 26" end
  elseif k == "hit" or k == "shit" then
    return nil, "viktig fra level " .. maxl
  end
  return nil, ""
end

local function spec(cls)
  if not GetNumTalentTabs then return nil end
  local best, bi, total = -1, nil, 0
  for i = 1, GetNumTalentTabs() do
    local a, b, c, _, e = GetTalentTabInfo(i)
    local pts = type(a) == "string" and tonumber(c) or tonumber(e) or 0
    total = total + pts
    if pts > best then best, bi = pts, i end
  end
  if best <= 0 then return nil end
  return bi, best, total
end

-- ---------------------------------------------------------------- ruten
local R = CreateFrame("Frame", "KontrollsenterRute", CharacterFrame, BackdropTemplateMixin and "BackdropTemplate" or nil)
R:SetWidth(236)
R:SetPoint("TOPLEFT", CharacterFrame, "TOPRIGHT", -32, -14)
if R.SetBackdrop then
  R:SetBackdrop({ bgFile = "Interface\\DialogFrame\\UI-DialogBox-Background", edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border",
                  tile = true, tileSize = 16, edgeSize = 14, insets = { left = 3, right = 3, top = 3, bottom = 3 } })
  R:SetBackdropColor(0, 0, 0, 0.88)
end
local title = R:CreateFontString(nil, "OVERLAY", "GameFontNormal")
title:SetPoint("TOPLEFT", 10, -9); title:SetText("Kontrollsenter – stats")
local close = CreateFrame("Button", nil, R, "UIPanelCloseButton")
close:SetPoint("TOPRIGHT", 2, 2); close:SetScale(0.8)
close:SetScript("OnClick", function()
  KontrollsenterStatsDB = KontrollsenterStatsDB or {}; KontrollsenterStatsDB.rute = false; R:Hide()
  print("|cff5b8cffKontrollsenter|r: ruten er skjult – /ks rute viser den igjen")
end)
local lines = {}
local function line(i)
  if not lines[i] then
    local l = R:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    l:SetWidth(216); l:SetJustifyH("LEFT"); l:SetWordWrap(true)
    lines[i] = l
  end
  return lines[i]
end

local function colored(ok, t) if ok == nil then return t end return (ok and "|cff3ccf7e" or "|cffffa040") .. t .. "|r" end

local function update()
  if not R:IsShown() then return end
  local _, cls = UnitClass("player"); local lvl = UnitLevel("player") or 1
  local list = PRIO[cls] or {}
  local si, pts = spec(cls)
  local entry = si and list[si]
  local keys, why, role, head
  if entry then
    keys, why, role = entry[2], entry[3], entry[4]
    if ratings() and TBC[cls] and TBC[cls][si] then keys = TBC[cls][si] end
    head = string.format("%s · %s (%d poeng)", UnitClass("player"), entry[1], pts)
  else
    keys, why, role = LEVELING[cls] or { "sta" }, "Mens du levler: hovedegenskapen og Stamina gir mest.", "dps"
    head = string.format("%s · level %d – %s", UnitClass("player"), lvl, lvl < 10 and "talenter fra level 10" or "ingen talenter valgt")
  end
  local main
  for _, k in ipairs(keys) do if BASEI[k] and k ~= "sta" then main = k; break end end
  local out = { "|cffffd100" .. head .. "|r", " ", "|cffffffffSatse på" .. (role == "dps" and " (mest skade):" or ":") .. "|r" }
  for i, k in ipairs(keys) do
    local v, vt = value(k)
    local tv, tt = target(k, lvl, main, role)
    local ok = (tv and v) and (v >= tv) or nil
    out[#out + 1] = string.format("%d. %s  %s  |cff9a9bab%s|r", i, NAME[k] or k, colored(ok, vt), tt)
  end
  out[#out + 1] = " "
  out[#out + 1] = "|cff9a9bab" .. why .. "|r"
  if role ~= "dps" then
    for i, e in ipairs(list) do
      if e[4] == "dps" then
        local ks = (ratings() and TBC[cls] and TBC[cls][i]) or e[2]
        local nm = {}
        for j = 1, math.min(4, #ks) do nm[j] = NAME[ks[j]] or ks[j] end
        out[#out + 1] = " "
        out[#out + 1] = "|cffffffffFor mest skade (" .. e[1] .. "):|r " .. table.concat(nm, " > ")
        break
      end
    end
  end
  local unspent = (UnitCharacterPoints and UnitCharacterPoints("player")) or (GetUnspentTalentPoints and GetUnspentTalentPoints()) or 0
  if (tonumber(unspent) or 0) > 0 then
    out[#out + 1] = " "
    out[#out + 1] = "|cffffa040Du har " .. unspent .. " ubrukte talentpoeng – trykk N.|r"
  end
  local y = -30
  for i, t in ipairs(out) do
    local l = line(i); l:ClearAllPoints(); l:SetPoint("TOPLEFT", 10, y); l:SetText(t); l:Show()
    y = y - math.max(12, l:GetStringHeight() + 2)
  end
  for i = #out + 1, #lines do lines[i]:Hide() end
  R:SetHeight(-y + 10)
end

local function wanted() return not (KontrollsenterStatsDB and KontrollsenterStatsDB.rute == false) end
R:SetScript("OnShow", update)
CharacterFrame:HookScript("OnShow", function() if wanted() then R:Show(); update() else R:Hide() end end)
local ev = CreateFrame("Frame")
for _, e in ipairs({ "UNIT_INVENTORY_CHANGED", "UNIT_STATS", "PLAYER_LEVEL_UP", "CHARACTER_POINTS_CHANGED",
                     "PLAYER_TALENT_UPDATE", "UNIT_AURA", "PLAYER_EQUIPMENT_CHANGED" }) do pcall(ev.RegisterEvent, ev, e) end
ev:SetScript("OnEvent", function(_, e, unit) if (unit == nil or unit == "player") and R:IsShown() then update() end end)

-- /ks rute – av/på (resten av /ks er som før)
local old = SlashCmdList.KONTROLLSENTER
SlashCmdList.KONTROLLSENTER = function(msg)
  if msg and msg:lower():match("^%s*rute") then
    KontrollsenterStatsDB = KontrollsenterStatsDB or {}
    KontrollsenterStatsDB.rute = not wanted()
    if wanted() and CharacterFrame:IsShown() then R:Show(); update() elseif not wanted() then R:Hide() end
    print("|cff5b8cffKontrollsenter|r: stat-ruten ved karakterpanelet er " .. (wanted() and "på" or "av"))
    return
  end
  if old then old(msg) end
end
R:Hide()
