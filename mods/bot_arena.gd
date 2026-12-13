extends Node
## 恶魔轮盘 Bot 桌子 —— autoload 入口。
##
## 由游戏目录的 override.cfg 注入，职责：
##   1. 校验 mp_debugging 与 BotTableRuntime.json，避免残留配置导致原版黑屏
##   2. 恢复玩家原版语言设置（原版 mp_debugging 会强制设为 EN）
##   3. 将启动器里的自定义对局规则（回合数、血量、道具池、弹夹配比、跳过开场）注入 GlobalVariables
##   4. 切入 multiplayer/scenes/mp_main.tscn，并在 2 秒开局倒计时结束前挂载 BotDriver

const MP_MAIN := "res://multiplayer/scenes/mp_main.tscn"
const RUNTIME_NAME := "BotTableRuntime.json"
const OPTIONS_SAVE := "user://buckshotroulette_options_12.shell"

var cfg := {}


func _ready() -> void:
	var has_cfg := _load()
	print("[BOT] autoload 挂载，mp_debugging=", GlobalVariables.mp_debugging, " has_cfg=", has_cfg)
	if not GlobalVariables.mp_debugging:
		print("[BOT] 检测到未启用 mp_debugging，保持原版启动流程")
		return
	# 禁用原版 mp_debugging 裸露的变速/冻结/切语言调试热键（- / , / . / End / Q / E），避免误触卡死
	GlobalVariables.set_process_unhandled_input(false)
	_restore_locale()
	_apply_match_customization()
	call_deferred("_boot")


func _load() -> bool:
	var p := OS.get_executable_path().get_base_dir().path_join(RUNTIME_NAME)
	if FileAccess.file_exists(p):
		var d = JSON.parse_string(FileAccess.get_file_as_string(p))
		if d is Dictionary:
			cfg = d
			return true
	print("[BOT] 未找到或无法解析 ", RUNTIME_NAME, "，将使用默认 4 人配置")
	return false


func _restore_locale() -> void:
	var target_lang := ""
	if FileAccess.file_exists(OPTIONS_SAVE):
		var f := FileAccess.open(OPTIONS_SAVE, FileAccess.READ)
		if f != null:
			var saved = f.get_var()
			f.close()
			if saved is Dictionary and saved.has("setting_language"):
				target_lang = String(saved["setting_language"])
	if target_lang == "":
		var sys_lang := OS.get_locale_language().to_lower()
		if sys_lang == "zh":
			var full := OS.get_locale().to_lower()
			target_lang = "ZHT" if ("tw" in full or "hk" in full or "hant" in full) else "ZHS"
	if target_lang != "":
		TranslationServer.set_locale(target_lang)
		print("[BOT] 恢复界面语言 -> ", target_lang)


## 将 JSON 中的自定义规则做严格 int/bool 清洗后注入原版 GlobalVariables
func _apply_match_customization() -> void:
	var raw = cfg.get("match_customization", null)
	if not (raw is Dictionary):
		return

	var num_rounds := clampi(int(raw.get("number_of_rounds", 3)), 1, 3)
	var skip_intro := bool(raw.get("skipping_intro", true))

	var base_dict: Dictionary = GlobalVariables.debug_match_customization.duplicate(true)
	base_dict["number_of_rounds"] = num_rounds
	base_dict["skipping_intro"] = skip_intro

	var raw_rounds = raw.get("round_property_array", [])
	var raw_round_map := {}
	if raw_rounds is Array:
		for r in raw_rounds:
			if r is Dictionary and r.has("round_index"):
				var ridx := int(r["round_index"])
				if ridx >= 0 and ridx <= 2:
					raw_round_map[ridx] = r

	var dst_rounds = base_dict.get("round_property_array", [])
	if dst_rounds is Array:
		for dst_r in dst_rounds:
			if not (dst_r is Dictionary):
				continue
			var ridx := int(dst_r.get("round_index", 0))
			if not raw_round_map.has(ridx):
				continue
			var src_r: Dictionary = raw_round_map[ridx]

			var sh := int(src_r.get("starting_health", -1))
			dst_r["starting_health"] = -1 if sh <= 0 else clampi(sh, 1, 6)

			# 道具池限额与开关
			var src_item_map := {}
			var src_items = src_r.get("item_properties", [])
			if src_items is Array:
				for it in src_items:
					if it is Dictionary and it.has("item_id"):
						src_item_map[int(it["item_id"])] = it
			var dst_items = dst_r.get("item_properties", [])
			if dst_items is Array:
				for dst_it in dst_items:
					if not (dst_it is Dictionary):
						continue
					var iid := int(dst_it.get("item_id", -1))
					if not src_item_map.has(iid):
						continue
					var src_it: Dictionary = src_item_map[iid]
					dst_it["item_id"] = iid
					dst_it["max_per_player"] = clampi(int(src_it.get("max_per_player", dst_it["max_per_player"])), 1, 8)
					dst_it["max_on_table"] = clampi(int(src_it.get("max_on_table", dst_it["max_on_table"])), 1, 32)
					dst_it["is_ingame"] = bool(src_it.get("is_ingame", true))

			# 4 轮装填序列
			var src_seq_map := {}
			var src_seqs = src_r.get("shell_load_properties", [])
			if src_seqs is Array:
				for sq in src_seqs:
					if sq is Dictionary and sq.has("sequence_index"):
						src_seq_map[int(sq["sequence_index"])] = sq
			var dst_seqs = dst_r.get("shell_load_properties", [])
			if dst_seqs is Array:
				for dst_sq in dst_seqs:
					if not (dst_sq is Dictionary):
						continue
					var sidx := int(dst_sq.get("sequence_index", 0))
					if not src_seq_map.has(sidx):
						continue
					var src_sq: Dictionary = src_seq_map[sidx]
					var ni := int(src_sq.get("number_of_items", -1))
					dst_sq["number_of_items"] = -1 if ni < 0 else clampi(ni, 0, 8)

					var nl := int(src_sq.get("number_of_lives", -1))
					var nb := int(src_sq.get("number_of_blanks", -1))
					if nl < 0 or nb < 0:
						dst_sq["number_of_lives"] = -1
						dst_sq["number_of_blanks"] = -1
					else:
						nl = clampi(nl, 0, 10)
						nb = clampi(nb, 0, 10)
						if nl + nb <= 0:
							nl = 1
						elif nl + nb > 10:
							nb = maxi(0, 10 - nl)
						dst_sq["number_of_lives"] = nl
						dst_sq["number_of_blanks"] = nb

	GlobalVariables.active_match_customization_dictionary = base_dict
	GlobalVariables.debug_round_index_to_end_game_at = num_rounds - 1
	GlobalVariables.skipping_intro = skip_intro
	print("[BOT] 已应用自定义规则：回合=", num_rounds, " 跳过开场=", skip_intro)


func _boot() -> void:
	await get_tree().create_timer(0.8, true).timeout
	# 再应用一次，确保覆盖 GlobalVariables._ready() 里的默认值
	_apply_match_customization()
	var cur := get_tree().current_scene
	if cur == null or String(cur.name) != "mp_main":
		print("[BOT] 切换到 mp_main")
		var err := get_tree().change_scene_to_file(MP_MAIN)
		if err != OK:
			print("[BOT] 切场景失败 err=", err)
			return

	# 等待 mp_main 与 instance_property_array 就绪（抢在原版 2 秒 StartRound 前介入）
	var main: Node = null
	for _i in range(120):
		await get_tree().create_timer(0.05, true).timeout
		var candidate := get_tree().root.get_node_or_null("mp_main")
		if candidate == null:
			continue
		var inter := candidate.get_node_or_null("standalone managers/interactions/interaction intermediary")
		if inter == null:
			continue
		var handler = inter.get("instance_handler")
		if handler == null:
			continue
		var arr = handler.get("instance_property_array")
		if arr is Array and arr.size() > 0:
			main = candidate
			break

	if main == null:
		print("[BOT] 等待 mp_main 就绪超时")
		return
	_start_driver(main)


func _start_driver(main: Node) -> void:
	if not is_instance_valid(main):
		return
	if main.get_node_or_null("BotDriver") != null:
		return
	var dir := String(cfg.get("bot_table_dir", ""))
	var path := dir.path_join("mods/bot_driver.gd") if dir != "" else ""
	if path == "" or not FileAccess.file_exists(path):
		path = OS.get_executable_path().get_base_dir().path_join("BotTable/mods/bot_driver.gd")
	if not FileAccess.file_exists(path):
		print("[BOT] 找不到 bot_driver.gd")
		return
	var src := FileAccess.get_file_as_string(path)
	if src.is_empty():
		print("[BOT] bot_driver.gd 是空的")
		return
	var script := GDScript.new()
	script.source_code = src
	var err := script.reload()
	print("[BOT] driver 编译 err=", err)
	if err != OK:
		return
	var node: Node = script.new()
	node.name = "BotDriver"
	# 挂在 mp_main 下，退出牌桌切回大厅时自动随场景释放
	main.add_child(node)
	print("[BOT] driver 已挂载到 mp_main")
