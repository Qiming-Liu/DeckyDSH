import type { Locale } from "../utils/i18n";

/**
 * Short names and descriptions of the skills the plugin ships, for Settings > Skills.
 * A skill missing here (a player's own) shows its SKILL.md name and description.
 */
export const SKILL_TEXT: Record<string, Record<Locale, [string, string]>> = {
  "player-context": {
    en: ["What you are doing", "Screen, running game, device state, and a record of recent games, Steam pages, downloads and heat."],
    "zh-CN": ["你在做什么", "屏幕截图、正在运行的游戏、设备状态，以及最近的游戏、Steam 页面、下载和温度记录。"],
    "zh-TW": ["你在做什麼", "螢幕截圖、正在執行的遊戲、裝置狀態，以及最近的遊戲、Steam 頁面、下載和溫度紀錄。"],
  },
  steam: {
    en: ["Steam", "Your library, starting and stopping games, launch options, Proton, non-Steam games, and Steam's own menus and settings."],
    "zh-CN": ["Steam", "游戏库、启动和关闭游戏、启动选项、Proton、非 Steam 游戏，以及 Steam 自己的菜单和设置。"],
    "zh-TW": ["Steam", "遊戲庫、啟動和關閉遊戲、啟動選項、Proton、非 Steam 遊戲，以及 Steam 自己的選單和設定。"],
  },
  "game-files": {
    en: ["Game folders and saves", "Game folders and the SD card: add, rename, move, remove; find, back up, restore and move saves."],
    "zh-CN": ["游戏文件和存档", "游戏文件夹和 SD 卡：添加、改名、挪动、删除；查找、备份、恢复和挪动存档。"],
    "zh-TW": ["遊戲檔案和存檔", "遊戲資料夾和 SD 卡：新增、改名、移動、刪除；尋找、備份、還原和移動存檔。"],
  },
  "game-tweaks": {
    en: ["Game tweaks", "Researches and changes things inside single-player games: stats, gold, FPS, mods."],
    "zh-CN": ["改游戏", "查资料并修改单机游戏里的东西：属性、金币、帧率、Mod。"],
    "zh-TW": ["改遊戲", "查資料並修改單機遊戲裡的東西：屬性、金幣、幀率、Mod。"],
  },
  "game-troubleshoot": {
    en: ["Fix games", "Games that will not start, crash, stutter, or lose sound or controls."],
    "zh-CN": ["修游戏", "打不开、闪退、卡顿、没声音或手柄失灵的游戏。"],
    "zh-TW": ["修遊戲", "打不開、閃退、卡頓、沒聲音或手把失靈的遊戲。"],
  },
  device: {
    en: ["Device", "Battery, heat and health; volume, Bluetooth, Wi-Fi and power; apps and Decky plugins."],
    "zh-CN": ["设备", "电池、温度和健康状况；音量、蓝牙、Wi-Fi 和电源；应用和 Decky 插件。"],
    "zh-TW": ["裝置", "電池、溫度和健康狀況；音量、藍牙、Wi-Fi 和電源；應用程式和 Decky 外掛。"],
  },
  caveman: {
    en: ["Caveman mode", "Every new chat answers in very short, plain sentences. Say \"talk normally\" to switch it off in a chat, or turn it off here."],
    "zh-CN": ["原始人模式", "每个新会话都用很短、很直白的话回答。在会话里说\"正常说话\"可以临时关掉，在这里关闭则一直关掉。"],
    "zh-TW": ["原始人模式", "每個新工作階段都用很短、很直白的話回答。在對話裡說「正常說話」可以暫時關掉，在這裡關閉則一直關掉。"],
  },
  "storage-cleanup": {
    en: ["Free up space", "Finds what fills storage and deletes safe items after you agree."],
    "zh-CN": ["清理空间", "找出占空间的东西，经你同意后删除安全的项目。"],
    "zh-TW": ["清理空間", "找出佔空間的東西，經你同意後刪除安全的項目。"],
  },
};
