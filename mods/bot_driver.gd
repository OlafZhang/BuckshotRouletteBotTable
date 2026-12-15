extends Node
## 恶魔轮盘 Bot 桌子 —— 决策与协议驱动层
##
## 设计原则：
##   1. 严格走游戏官方 request -> MP_PacketVerification -> 权威广播链路
##   2. 每个 Bot 维护独立的合法 Belief（公开弹药配比 + 每次揭示退弹 + 自身放大镜/电话私密信息 + 桌面逆变器观测）
##   3. 支持 2/3/4 人真实牌桌（开局前移除多余座位，触发原版对应人数的血量/弹药/道具规则）
##   4. 完整覆盖全部 9 种多人联机道具：手锯、放大镜、干扰器、香烟、啤酒、电话、肾上腺素、逆变器、遥控器

const RUNTIME_NAME := "BotTableRuntime.json"
const AGENT_STATE_NAME := "BotTableAgentState.json"
const AGENT_ACTION_NAME := "BotTableAgentAction.json"

## 拟人节奏（毫秒区间）。所有动作之间的等待都从这里取，
## 可在 BotTableRuntime.json 的 pacing 段逐项覆盖（值可为 [最小值, 最大值]）。
const DEFAULT_PACING := {
	"action": [3000, 5000],     # 用道具 / 开枪之间的思考停顿
	"grab": [2000, 3200],       # 抓一件、放一件：等抬箱与落箱动画播完
	"pickup": [2800, 3800],     # 拾枪到扣扳机：等举枪、上膛动画播完
	"secondary": [3000, 5000],  # 干扰器 / 肾上腺素：第一步播完再选目标
}

const ITEM_HANDSAW := 1
const ITEM_MAGNIFIER := 2
const ITEM_JAMMER := 3
const ITEM_CIGARETTES := 4
const ITEM_BEER := 5
const ITEM_PHONE := 6
const ITEM_ADRENALINE := 8
const ITEM_INVERTER := 9
const ITEM_REMOTE := 10

const LIVE := 1
const BLANK := 0
const UNKNOWN := -1

## 四鬼性格权重
const PERSONAS := {
	# aware：注意到「别人那几枪」的概率。自己的动作必然注意到。
	#        这不是作弊开关，而是注意力——真人也会漏记对家打出的是实是空。
	# infer：推断力。剩余弹序只剩一类时，它愿不愿意把整条弹序补全。
	"Blinky": {"aggr": 1.75, "risk": 0.35, "info": 0.65, "hoard": 0.05, "patience": 0.10, "noise": 0.05, "pick": "weakest", "aware": 0.95, "infer": 0.80},
	"Pinky":  {"aggr": 1.00, "risk": 0.65, "info": 1.15, "hoard": 0.85, "patience": 0.75, "noise": 0.05, "pick": "threat", "aware": 0.88, "infer": 0.90},
	"Inky":   {"aggr": 1.05, "risk": 0.85, "info": 1.80, "hoard": 0.25, "patience": 0.35, "noise": 0.05, "pick": "strongest", "aware": 0.99, "infer": 1.00},
	"Clyde":  {"aggr": 0.80, "risk": 1.45, "info": 0.85, "hoard": 0.30, "patience": 0.20, "noise": 0.55, "pick": "random", "aware": 0.68, "infer": 0.45},
	"Human":  {"aggr": 1.20, "risk": 0.80, "info": 1.20, "hoard": 0.20, "patience": 0.40, "noise": 0.08, "pick": "threat", "aware": 1.00, "infer": 1.00},
}

var main: Node = null
var inter: Node = null
var game_state: Node = null
var handler: Node = null
var packets: Node = null
var cfg := {}

var _roles := {}                 # socket -> {"role": "human"|"bot"|"agent", "persona": String, "label": String}
var _name_by_uid := {}           # user_id -> 显示名称（供 3D 头顶名与结算统计对齐）
var _active_seats := []          # 实际在桌座位列表
var _seat_gate := {}             # socket -> 下次抓/放道具时间戳
var _grab_seen := {}             # socket -> 是否已进入本轮抓取阶段（首次进入先停一拍再动手）
var _action_gate := 0            # 全局回合动作节流时间戳
var _pacing := {}                # 节奏档位 -> [lo_ms, hi_ms]
var _log_t := 0.0
var _last_sig := ""

# --- 外部接管（LLM / agent 座位）------------------------------------------
var _agent_enabled := false      # 是否有一张座位交给外部 agent
var _agent_seat := -1
var _agent_state_path := ""
var _agent_action_path := ""
var _agent_seq := 0              # 每次轮到我且局面变化时 +1，外部动作必须回传同一个值
var _agent_turn_key := ""        # 当前观察轮的指纹，用于判断局面是否变化
var _agent_deadline := 0         # 本轮的等待截止时间，超时回退到内置策略
var _agent_timeout_ms := 45000
var _agent_state_last := ""      # 上次写出的观察 JSON，避免重复落盘
var _agent_watch_t := 0.0        # 观察刷新节流计时
var _agent_events := []          # [{t, text}] 全场事件流，交给外部读「这一手之间发生了什么」
var _agent_turn_mark := 0        # 上一手导出后的事件下标
var _agent_plan := []            # 外部一次下达的动作组合，按节奏逐步执行
var _round_loaded := {"live": 0, "blank": 0}   # 本轮装填总量（公开信息）
var _prev_jammed := {}           # socket -> 上一帧是否被干扰
var _shot_socket := -1           # 最近一次开枪的座位，用来给退弹事件归属
var _shot_target := -1           # 最近一次开枪的目标
var _shot_at := 0
var _shot_kind := ""             # "shot" | "beer"
var _eject_by := -1              # 最近一颗被打出/退掉的弹归属
var _eject_pending_socket := -1  # 驱动刚发出的动作座位（等游戏退弹确认，消费一次即清）
var _eject_pending_kind := ""    # "shot" | "beer"
var _eject_pending_at := 0
var _eject_pending_seq := 0      # 发起开枪/啤酒时的 agent seq，用于给 last_result 做精准匹配
var _chamber_flips := 0          # 全局观测到的「当前枪膛这一发」逆变器翻转次数（退弹/装填后归零）
var _waiting_round_load := false # 新场次刚进入，等待本场第一次真正装弹（屏蔽上一场残余弹夹与磁铁清桌）
var _prev_loading := false       # 上一帧 MAIN_shotgun_loading_in_progress，用于捕捉装填上升沿
var _prev_jam_checked := {}      # socket -> 上一帧是否已跳过一次干扰（处于免疫期）
var _pickup_wait_since := 0      # 0 号位拾枪等待 look_manager.checking 的起始时间（防卡死兜底）
var _prev_fp_has_turn := false   # 上一帧主视角 has_turn，用于捕捉 PassTurn 上升沿
var _fp_turn_ready_at := 0       # 主视角等待 PassTurn -> GiveTurnPermissions 0.3s 协程落地的截止时间
var _load_seq := 0               # 本场内第几轮装填（1 起，用于把 4 轮装填写清楚）
var _load_pending_at := 0        # 配比包未到齐时的首次等待时间（超时兜底，避免整局不更新 belief）
var _last_eject_sig := ""        # 上一发「打出」事件的签名，用来去掉重复记录
var _last_eject_at := 0
var _eject_target := -1
var _eject_at := 0
var _prev_winning := false
var _last_winner := -1           # 最近一场的赢家 socket（-1 表示还没结算完）

# --- 独立 Belief 与局内状态 ---------------------------------------------
var _belief := {}                # socket -> {"live": int, "blank": int, "known": Dictionary}
var _shell_table := {}           # socket -> [{value, src, flipped}] 弹序表（原始值；逆变器只记翻转次数）
var _known_src := {}             # socket -> {offset: "magnifier"|"phone"|"inference"|"inverted"}
# 每个座位自己的观察账本：公开事件不是「驱动替所有人记」，而是逐个座位决定记不记得住。
var _obs_noticed := {}           # socket -> 累计注意到的公开事件数
var _obs_missed := {}            # socket -> 累计漏看的公开事件数
var _obs_missed_at := {}         # socket -> 最近一次漏看的时间戳（调试用）
var _unreliable := {}            # socket -> 本轮账目是否已被漏看污染（污染后不再用计数推断）
var _agent_last_result := {}     # 自己最近一次开枪 / 啤酒的实际结果，回执给外部
var _agent_game_over_sent := false
var _agent_just_died := false
var _prev_len := -1
var _prev_seq0 := ""             # 上一帧弹夹首发的真实值：这一帧被打出的就是它
var _ejected_live := 0           # 本轮已打出的实弹数（配比校验用）
var _ejected_blank := 0          # 本轮已打出的空包数
var _prev_round_idx := -99
var _prev_inverter_total := 0
var _phone_used_this_shot := false
var _inverted_this_shot := false
var _remote_used_this_shot := false
var _pending_info := {}          # {"seat", "kind": "magnifier"|"phone", "before", "steal", "deadline"}
var _pending_secondary := {}     # {"seat", "item_id", "target", "grid", "target_item_id", "ready_at", "deadline"}
var _focus_by_seat := {}         # socket -> 主目标 socket
var _focus_tick := {}            # socket -> 锁定时间
var _hurt_by := {}               # victim_socket -> {attacker_socket: count}
var _prev_hp := {}               # socket -> 上一帧血量

# --- 观战 HUD 数据导出（仅 human_autopilot=true 时启用，由启动器原生高清悬浮窗渲染）---
const HUD_STATE_NAME := "BotTableHud.json"
# 旁观记录：整局事件流水逐行落盘，供外部事后复盘。人类自己玩的一局也要留痕。
const SPECTATE_LOG_NAME := "BotTableSpectate.jsonl"
var _hud_active := false
var _hud_user_hidden := false
var _hud_refresh_t := 0.0
var _hud_state_path := ""
var _hud_tmp_path := ""
var _hud_last_json := ""
var _hud_log: PackedStringArray = PackedStringArray()
var _spectate_path := ""          # 旁观日志落盘路径（空表示不记录）
var _spectate_on := true          # 人类自己玩也记录，方便事后复盘


func _ready() -> void:
	randomize()
	_load_cfg()
	_load_pacing()
	main = get_parent()
	if not is_instance_valid(main) or String(main.name) != "mp_main":
		main = get_tree().root.get_node_or_null("mp_main")
	if not is_instance_valid(main):
		print("[DRV] 找不到 mp_main")
		return
	inter = main.get_node_or_null("standalone managers/interactions/interaction intermediary")
	if not is_instance_valid(inter):
		print("[DRV] 找不到 interaction intermediary")
		return
	game_state = inter.get("game_state")
	handler = inter.get("instance_handler")
	packets = inter.get("packets")
	if not is_instance_valid(game_state) or not is_instance_valid(handler) or not is_instance_valid(packets):
		print("[DRV] 核心管理器未就绪")
		return

	_build_roles()
	_apply_table_seats_and_names()
	call_deferred("_sync_nametags")
	_init_beliefs(0, 0)
	print("[DRV] 开桌就绪，在桌角色：", _roles)
	_setup_agent()
	_hud_active = bool(cfg.get("human_autopilot", false)) or _agent_enabled
	if _hud_active:
		var base_dir := _data_dir()
		_hud_state_path = base_dir.path_join(HUD_STATE_NAME)
		_hud_tmp_path = base_dir.path_join(HUD_STATE_NAME + ".tmp")
		_write_hud_state(true)
		print("[DRV] 观战原生高清 HUD 数据通道已开启（按 H 可隐藏/显示）")
	_setup_spectate()
	set_process(true)


func _load_cfg() -> void:
	var p := OS.get_executable_path().get_base_dir().path_join(RUNTIME_NAME)
	if FileAccess.file_exists(p):
		var d = JSON.parse_string(FileAccess.get_file_as_string(p))
		if d is Dictionary:
			cfg = d
			return
	print("[DRV] 未读到 ", RUNTIME_NAME, "，使用默认 4 人配置")


## 读取拟人节奏。JSON 里只写某个键，就只覆盖那一档，其余保持默认。
func _load_pacing() -> void:
	_pacing = DEFAULT_PACING.duplicate(true)
	var raw = cfg.get("pacing", null)
	if not (raw is Dictionary):
		return
	for k in raw.keys():
		var v = raw[k]
		var lo := 0
		var hi := 0
		if v is Array and v.size() >= 2:
			lo = maxi(0, int(v[0]))
			hi = maxi(lo, int(v[1]))
		elif v is int or v is float:
			lo = maxi(0, int(v))
			hi = lo
		else:
			continue
		# 第三人称放道具在原版 MP_HandManager.Hand_PlaceItem 中有 0.2s 异步落盘延迟，
		# grab 间隔低于 300ms 会覆盖 hands.active_id 导致桌面生成错误的道具 ID。
		if String(k) == "grab":
			lo = maxi(300, lo)
			hi = maxi(lo, hi)
		_pacing[String(k)] = [lo, hi]
		print("[DRV] 节奏覆盖 ", k, " -> ", lo, "-", hi, "ms")


func _pace_ms(kind: String) -> int:
	var r = _pacing.get(kind, DEFAULT_PACING.get(kind, [4000, 8000]))
	if not (r is Array) or r.size() < 2:
		return 4000
	var lo := int(r[0])
	var hi := maxi(lo, int(r[1]))
	return randi_range(lo, hi)


## agent 通道 / 旁观流水 / HUD 快照统一落在工作区（bot_table_dir）。
## 这样外部 agent 只读写工作区就能接管，不必越权写游戏安装目录；
## 只有 exe 补丁、override.cfg、BotTableRuntime.json 仍必须写游戏目录。
func _data_dir() -> String:
	var dir := String(cfg.get("bot_table_dir", "")).strip_edges()
	if dir != "":
		return dir
	return OS.get_executable_path().get_base_dir()


## 若这份配置把主视角座位交给外部 agent，就准备好观察 / 动作两个数据文件。
func _setup_agent() -> void:
	if String(cfg.get("human_controller", "human")) != "external":
		return
	_agent_seat = int(cfg.get("human_seat", 0))
	_agent_timeout_ms = clampi(int(cfg.get("agent_timeout_ms", 45000)), 3000, 600000)
	var base_dir := _data_dir()
	_agent_state_path = base_dir.path_join(AGENT_STATE_NAME)
	_agent_action_path = base_dir.path_join(AGENT_ACTION_NAME)
	if FileAccess.file_exists(_agent_action_path):
		DirAccess.remove_absolute(_agent_action_path)
	_agent_enabled = true
	print(
		"[DRV] 外部 agent 接管 s", _agent_seat, " 号座位：观察 -> ", AGENT_STATE_NAME,
		"，动作 <- ", AGENT_ACTION_NAME, "（单步超时 ", _agent_timeout_ms, "ms 后回退内置策略）"
	)


func _build_roles() -> void:
	_roles.clear()
	_active_seats.clear()

	var human_seat := int(cfg.get("human_seat", 0))
	var autopilot := bool(cfg.get("human_autopilot", false))
	var agent_mode := String(cfg.get("human_controller", "human")) == "external"
	var bots_cfg = cfg.get("bots", [])
	var bot_map := {}

	if bots_cfg is Array:
		for b in bots_cfg:
			if b is Dictionary and b.has("seat"):
				var s := int(b["seat"])
				if s >= 0 and s < 4:
					var pname := String(b.get("persona", "Blinky"))
					if not PERSONAS.has(pname):
						pname = "Blinky"
					bot_map[s] = pname

	# 兜底：若配置缺失 bots，默认 3 个 bot
	if bot_map.is_empty():
		bot_map = {1: "Blinky", 2: "Pinky", 3: "Inky"}

	var seat_set := {}
	seat_set[human_seat] = true
	var raw_active = cfg.get("active_seats", [])
	if raw_active is Array and not raw_active.is_empty():
		for item in raw_active:
			var s := int(item)
			if s >= 0 and s < 4:
				seat_set[s] = true
	for s in bot_map.keys():
		seat_set[int(s)] = true

	# 统计重复性格以便加编号区分
	var persona_counts := {}
	for s in range(4):
		if not seat_set.has(s):
			continue
		if s == human_seat and not autopilot:
			continue
		var pname := String(bot_map.get(s, "Blinky"))
		persona_counts[pname] = int(persona_counts.get(pname, 0)) + 1

	var persona_seen := {}
	for s in range(4):
		if not seat_set.has(s):
			continue
		_active_seats.append(s)
		if s == human_seat and not autopilot:
			if agent_mode:
				_roles[s] = {"role": "agent", "persona": "Human", "label": "AGENT"}
				continue
			var human_name := ""
			var gs := get_node_or_null("/root/GlobalSteam")
			if is_instance_valid(gs):
				human_name = String(gs.get("STEAM_NAME"))
			if human_name.strip_edges() == "":
				human_name = "YOU"
			_roles[s] = {"role": "human", "persona": "Human", "label": human_name}
		else:
			var pname := String(bot_map.get(s, "Blinky"))
			var label := pname
			if int(persona_counts.get(pname, 0)) > 1:
				var idx := int(persona_seen.get(pname, 0)) + 1
				persona_seen[pname] = idx
				label = "%s #%d" % [pname, idx]
			_roles[s] = {"role": "bot", "persona": pname, "label": label}


## 在原版 StartMainGame 的 2 秒倒计时结束前移除未上桌的座位，并同步在桌名字
func _apply_table_seats_and_names() -> void:
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return

	var already_started := int(game_state.get("MAIN_active_round_index")) >= 0
	var desired_active := int(cfg.get("human_seat", 0))
	if not _active_seats.has(desired_active) and not _active_seats.is_empty():
		desired_active = int(_active_seats[0])
	var keep_ids := {}
	var name_by_id := {}
	_name_by_uid.clear()

	for p in arr.duplicate():
		if not is_instance_valid(p):
			continue
		var s := int(p.socket_number)
		var uid := int(p.user_id)
		if _active_seats.has(s) or already_started:
			if not _active_seats.has(s):
				_active_seats.append(s)
				_roles[s] = {"role": "bot", "persona": "Clyde", "label": "Clyde"}
			var label := String(_role(s).get("label", p.user_name))
			p.user_name = label
			keep_ids[uid] = true
			name_by_id[uid] = label
			_name_by_uid[uid] = label
			# 禁用原版 mp_debugging 下裸露的调试热键（8 强用道具、2 伪造偷窃、M 隐名牌）
			var ii = p.get("item_interaction")
			if is_instance_valid(ii):
				ii.set_process_unhandled_input(false)
			var sm_in = p.get("state_manager")
			if is_instance_valid(sm_in):
				sm_in.set_process_unhandled_input(false)
			# 同步主视角 is_active 到目标座位，避免 --seat != 0 时第一人称画面/私密道具/音频仍绑在 0 号位对手 Bot，
			# 同时防止移除 0 号位后 intermed_properties 指向已释放对象导致崩溃。
			if not already_started:
				var make_active := (s == desired_active)
				p.set("is_active", make_active)
				p.set("cpu_enabled", not make_active)
				if is_instance_valid(sm_in) and sm_in.has_method("SetState"):
					sm_in.SetState()
				if make_active:
					inter.set("intermed_properties", p)
					inter.set("intermed_description", p.get("description"))
			# 非人类控制主视角（观战 / Agent 接管）时关闭鼠标桌面交互，防止误点窗口并发抢包
			if bool(p.get("is_active")) and String(_role(s).get("role")) != "human":
				p.set("major_permission_enabled", false)
		else:
			arr.erase(p)
			var root_node = p.get("instance_root")
			if is_instance_valid(root_node):
				root_node.call_deferred("queue_free")
			print("[DRV] 移除空余座位 socket=", s, " (原 ", p.user_name, ")")

	# 同步 GlobalSteam.LOBBY_MEMBERS 与 previous_member_steamid_array
	var gs := get_node_or_null("/root/GlobalSteam")
	var new_members := []
	if is_instance_valid(gs):
		var old_members = gs.get("LOBBY_MEMBERS")
		if old_members is Array:
			for m in old_members:
				if m is Dictionary and keep_ids.has(int(m.get("steam_id", -1))):
					var uid := int(m["steam_id"])
					new_members.append({
						"steam_id": uid,
						"steam_name": String(name_by_id.get(uid, m.get("steam_name", ""))),
					})
		gs.set("LOBBY_MEMBERS", new_members)
	handler.set("previous_member_steamid_array", new_members.duplicate())

	var lobby_ui = inter.get("ingame_lobby_ui")
	if is_instance_valid(lobby_ui) and lobby_ui.has_method("UpdateUserList"):
		lobby_ui.call_deferred("UpdateUserList")
	_sync_nametags()


## 同步刷新 3D 人物头顶名牌（Label3D，最长 19 字符）与鼠标检视名，替换原版 MIKE/RAM/CROM/BIT
func _sync_nametags() -> void:
	if not is_instance_valid(handler):
		return
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return
	for p in arr:
		if not is_instance_valid(p):
			continue
		var s := int(p.socket_number)
		var label := String(_role(s).get("label", p.user_name))
		p.user_name = label
		var sm = p.get("state_manager")
		if is_instance_valid(sm):
			var tag = sm.get("nametag")
			if is_instance_valid(tag):
				tag.text = label.left(19)
		var insp = p.get("inspection")
		if is_instance_valid(insp) and insp.has_method("SetName"):
			insp.SetName()


## 原版 mp_debugging 结算界面会直接显示数字 user_id（1234/111/222/333/-1），实时映射为真实名称
func _sync_outro_names() -> void:
	if not is_instance_valid(game_state) or _name_by_uid.is_empty():
		return
	var rm = game_state.get("round_manager")
	if not is_instance_valid(rm):
		return
	var outro = rm.get("outro")
	if not is_instance_valid(outro):
		return
	for prop in [
		"label_most_damage",
		"label_most_deaths",
		"label_the_chimney",
		"label_least_careful",
		"label_most_resourceful",
		"label_the_wealthiest",
	]:
		var lbl = outro.get(prop)
		if not is_instance_valid(lbl) or lbl.get_child_count() <= 2:
			continue
		var val_lbl = lbl.get_child(2)
		if not is_instance_valid(val_lbl):
			continue
		var cur := String(val_lbl.get("text"))
		if cur == "-1":
			val_lbl.set("text", "N/A")
		elif cur.is_valid_int():
			var uid := int(cur)
			if _name_by_uid.has(uid):
				val_lbl.set("text", String(_name_by_uid[uid]))


func _now() -> int:
	return Time.get_ticks_msec()


func _role(s: int) -> Dictionary:
	return _roles.get(s, {"role": "bot", "persona": "Blinky", "label": "Bot"})


func _persona(s: int) -> Dictionary:
	var pname := String(_role(s).get("persona", "Blinky"))
	return PERSONAS.get(pname, PERSONAS["Blinky"])


func _seat_by_socket(s: int):
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return null
	for q in arr:
		if is_instance_valid(q) and int(q.socket_number) == s:
			return q
	return null


## 校验该座位本地 user_inventory 对应槽位是否仍被占用。
## 原版跨场次清桌 MP_ItemRemover_Main 在 t=0.0s 先清 user_inventory，但要到 ~3.85s 动画后才清 MAIN_inventory_by_socket，
## 用此检查可消除清桌期间 3.85s 窗口内的幽灵道具残留与双数据源撕裂。
func _slot_occupied(p, grid_idx: int) -> bool:
	if not is_instance_valid(p) or grid_idx < 0:
		return false
	var inv = p.get("user_inventory")
	if not (inv is Array):
		return true
	if grid_idx >= inv.size():
		return false
	var d = inv[grid_idx]
	return d is Dictionary and not d.is_empty()


func _count(p, item_id: int) -> int:
	if not is_instance_valid(p):
		return 0
	var s := int(p.socket_number)
	var main_inv = game_state.get("MAIN_inventory_by_socket")
	if main_inv is Array and s >= 0 and s < main_inv.size():
		var slots = main_inv[s]
		if slots is Array:
			var cnt := 0
			for i in range(slots.size()):
				if not _slot_occupied(p, i):
					continue
				var d = slots[i]
				if d is Dictionary and not d.is_empty() and int(d.get("item_id", -1)) == item_id:
					if is_instance_valid(d.get("item_instance")):
						cnt += 1
			return cnt
	var arr = p.get("user_inventory_count_by_item_id")
	if arr is Array and item_id >= 0 and item_id < arr.size():
		return int(arr[item_id])
	return 0


func _inventory_used_count(p) -> int:
	var inv = p.get("user_inventory")
	if not (inv is Array):
		return 0
	var used := 0
	for d in inv:
		if d is Dictionary and not d.is_empty():
			used += 1
	return used


func _first_empty_grid(p) -> int:
	var inv = p.get("user_inventory")
	if not (inv is Array):
		return -1
	for i in range(inv.size()):
		var d = inv[i]
		if d is Dictionary and d.is_empty():
			return i
	return -1


func _grid_of(p, item_id: int) -> int:
	if not is_instance_valid(p):
		return -1
	var s := int(p.socket_number)
	var main_inv = game_state.get("MAIN_inventory_by_socket")
	if main_inv is Array and s >= 0 and s < main_inv.size():
		var slots = main_inv[s]
		if slots is Array:
			for i in range(slots.size()):
				if not _slot_occupied(p, i):
					continue
				var d = slots[i]
				if d is Dictionary and not d.is_empty() and int(d.get("item_id", -1)) == item_id:
					if is_instance_valid(d.get("item_instance")):
						return i
			return -1
	var inv = p.get("user_inventory")
	if inv is Array:
		for i in range(inv.size()):
			var d = inv[i]
			if d is Dictionary and not d.is_empty() and int(d.get("item_id", -1)) == item_id:
				return i
	return -1


func _max_hp_of(p) -> int:
	var start_hp := int(p.get("health_on_round_start"))
	if start_hp > 0 and start_hp <= 20:
		return start_hp
	var d = game_state.get("MAIN_active_round_dict")
	if d is Dictionary:
		var v := int(d.get("starting_health", 3))
		if v > 0:
			return v
	return 3


func _alive_sockets() -> Array:
	var out := []
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return out
	for q in arr:
		if is_instance_valid(q) and int(q.health_current) > 0:
			out.append(int(q.socket_number))
	out.sort()
	return out


func _current_shells_left() -> int:
	var seq_dict = game_state.get("MAIN_active_sequence_dict")
	if seq_dict is Dictionary:
		var sq = seq_dict.get("sequence_in_shotgun")
		if sq is Array:
			return sq.size()
	return maxi(0, _prev_len)


func _max_alive_opponent_hp(t: int) -> int:
	var best := 0
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return best
	for q in arr:
		if not is_instance_valid(q) or int(q.socket_number) == t:
			continue
		var qhp := int(q.health_current)
		if qhp > 0 and qhp <= 20 and qhp > best:
			best = qhp
	return best


func _next_alive_socket(from_socket: int, order: String) -> int:
	var alive := _alive_sockets()
	if alive.is_empty():
		return -1
	if not alive.has(from_socket):
		alive.append(from_socket)
		alive.sort()
	var idx := alive.find(from_socket)
	if idx < 0:
		return int(alive[0])
	var next_idx := (idx + 1) % alive.size() if order == "CW" else (idx - 1 + alive.size()) % alive.size()
	return int(alive[next_idx])


## 原版干扰器是两态机：is_jammed && !jammer_checked 表示下一回合将被跳过；
## 跳过一次后 jammer_checked 变 true 而 is_jammed 保持 true（免疫连续干扰），下一圈轮到时会当场解封正常行动。
func _will_skip_next_turn(p) -> bool:
	return is_instance_valid(p) and bool(p.get("is_jammed")) and not bool(p.get("jammer_checked"))


func _is_jam_immune(p) -> bool:
	return is_instance_valid(p) and bool(p.get("is_jammed")) and bool(p.get("jammer_checked"))


## 自行校验是否存在真正合法可偷的道具（规避原版 GetPropertyInvalidItems 在「肾上腺素 + 失效手锯/干扰器」混合时的漏判死锁）。
func _has_any_valid_steal(t: int, p) -> bool:
	return not _pick_any_valid_steal(t, p).is_empty()
# ---------------------------------------------------------------- Belief
func _init_beliefs(live: int, blank: int) -> void:
	_belief.clear()
	_known_src.clear()
	_shell_table.clear()
	_obs_noticed.clear()
	_obs_missed.clear()
	_obs_missed_at.clear()
	_unreliable.clear()
	for s in _active_seats:
		_init_seat_belief(int(s), live, blank, live + blank)


## 单个座位从「公开装填配比」重建自己的信念与弹序表。
## 配比是桌面上人人可见的大字，所以这一步对所有座位是同一个起点；
## 从这里往后，每次开枪都只交给各个座位自己处理，信念才开始分叉。
func _init_seat_belief(s: int, live: int, blank: int, n: int) -> void:
	_belief[s] = {"live": live, "blank": blank, "known": {}}
	_unreliable[s] = false   # 新的一轮重新记账，账目从未污染开始
	_obs_missed[s] = 0       # 按本轮统计漏看，避免上一轮的 (漏N) 误挂到新一轮
	# 弹序表：与当前弹夹逐位对齐，逆变器不写值、只记翻转次数
	var table := []
	for _i in range(n):
		table.append({"value": UNKNOWN, "src": "", "flipped": 0})
	if live == 0 and blank > 0:
		for it in table:
			it["value"] = BLANK
			it["src"] = "inference"
	elif blank == 0 and live > 0:
		for it in table:
			it["value"] = LIVE
			it["src"] = "inference"
	_shell_table[s] = table
	_table_sync_known(s)


## 这个座位有没有「注意到」一次公开事件。
## 自己动手或自己就是被瞄准/中枪的当事人时必然看见；其余旁观者按 aware 概率——
## 注意力低的 Bot 会漏记，几手之后各自的 belief 就自然分叉，而不是全场共用一份。
func _notices(s: int, kind: String, actor: int, target: int = -1) -> bool:
	if s == actor or (target >= 0 and s == target):
		return true
	var w := clampf(float(_persona(s).get("aware", 1.0)), 0.0, 1.0)
	if kind == "invert":
		w = clampf(w + 0.08, 0.0, 1.0)   # 逆变器有音效和翻转动效，比空放一枪更显眼
	return randf() < w


## 标记本座位本轮账目已受漏看污染，并清除此前仅凭计数推出来的 inference 弹位（保留放大镜/电话实物证据）。
func _mark_unreliable(s: int) -> void:
	_unreliable[s] = true
	var t := _table_of(s)
	var changed := false
	for x in t:
		if String(x.get("src", "")) == "inference":
			x["value"] = UNKNOWN
			x["src"] = ""
			changed = true
	if changed:
		_table_sync_known(s)


## 把一次公开事件推给某个座位的私有信念：信不信、记不记得，由这个座位自己决定。
func _observe_seat(s: int, ev: Dictionary) -> void:
	match String(ev.get("kind", "")):
		"load":
			_init_seat_belief(s, int(ev.get("live", 0)), int(ev.get("blank", 0)), int(ev.get("n", 0)))
		"eject":
			_observe_eject(s, ev)
		"invert":
			if _notices(s, "invert", int(ev.get("actor", -1))):
				_obs_noticed[s] = int(_obs_noticed.get(s, 0)) + 1
				_apply_invert_seat(s)
			else:
				_obs_missed[s] = int(_obs_missed.get(s, 0)) + 1
				_obs_missed_at[s] = _now()
				# 漏看逆变器同样会破坏原始弹种扣减守恒（下次打出时可能扣反 live/blank 并推出假 100% 结论），
				# 必须标记本轮不可信，禁止再凭计数推断。
				_mark_unreliable(s)


## 取某个已知弹位的证据来源（magnifier / phone / inference / inverted）。
func _known_src_of(s: int, offset: int) -> String:
	if not _known_src.has(s):
		return ""
	var m: Dictionary = _known_src[s]
	return String(m.get(offset, ""))


## 一次「打出一发」对某个座位意味着什么。漏看的人只能按自己当下的后验猜，
## 猜错的那一份偏差会留在信念里，直到自己开枪校准、或推断自愈把它清掉。
func _observe_eject(s: int, ev: Dictionary) -> void:
	var b := _belief_of(s)
	var t := _table_of(s)
	var shell := String(ev.get("shell", ""))
	var delta := maxi(1, int(ev.get("delta", 1)))
	var n := int(ev.get("n", 0))
	var actual := int(ev.get("actual", UNKNOWN))
	var from_driver := bool(ev.get("from_driver", false))
	var noticed := _notices(s, "eject", int(ev.get("actor", -1)), int(ev.get("target", -1)))
	# belief 的 live/blank 与弹序表 value 统一采用「装填时的原始属性」坐标系（与 MoreRollers 一致）：
	# 若本座位观察到第 0 发被逆变器翻过奇数次，实际打出的 shell 取反才是它在装填时的原始属性。
	var flipped0 := (not t.is_empty()) and (int(t[0]["flipped"]) % 2 == 1)

	if noticed:
		_obs_noticed[s] = int(_obs_noticed.get(s, 0)) + 1
		if shell == "live":
			if flipped0:
				b["blank"] = maxi(0, int(b["blank"]) - 1)
				if delta > 1:
					b["live"] = maxi(0, int(b["live"]) - (delta - 1))
			else:
				b["live"] = maxi(0, int(b["live"]) - delta)
		elif shell == "blank":
			if flipped0:
				b["live"] = maxi(0, int(b["live"]) - 1)
				if delta > 1:
					b["blank"] = maxi(0, int(b["blank"]) - (delta - 1))
			else:
				b["blank"] = maxi(0, int(b["blank"]) - delta)
	else:
		_obs_missed[s] = int(_obs_missed.get(s, 0)) + 1
		_obs_missed_at[s] = _now()
		# 从这一刻起，这个座位的账目不再可信：它可能会继续按比例猜，
		# 但本轮不许再拿这份账目去下「必是实弹/必是空包」的结论。
		_mark_unreliable(s)
		# 没看清这一发，就**不动账面**——硬猜着扣一个，等于往账本里掺进一个
		# 可能错的数，而后面每一次推断都会拿这个错数当真，最后产出假的 0% / 100%。
		# 宁可让账面上多留几发「不知道」，让概率退回按原始配比估，也不要制造
		# 一个确信的错误。这一点是参考 MoreRollers 的 split_bot 定下来的：
		# 公开信息精确记账，不确定就承认不确定。
		var src0 := _known_src_of(s, 0)
		var evidence := src0 == "magnifier" or src0 == "phone"
		# t[0]["value"] 本身已是原始属性，不受逆变器翻转影响
		if evidence and not t.is_empty():
			var orig0 := int(t[0]["value"])
			if orig0 == LIVE:
				b["live"] = maxi(0, int(b["live"]) - 1)
			elif orig0 == BLANK:
				b["blank"] = maxi(0, int(b["blank"]) - 1)

	# 弹夹物理上少了一发：所有人都要推进自己的表（这是事实，不是信念）。
	# 校准必须发生在 shift 之前，否则会拿下一发去和这一发比对，必然不符。
	if noticed and from_driver:
		_table_calibrate(s, actual)
	_table_shift(s, delta)
	_table_align(s, n)
	_table_infer(s)


## 逆变器翻转「当前这一发」：只累加翻转次数，绝不修改 belief 的原始 live/blank 计数。
## 这样无论首发已知还是未知、无论连续翻一次还是两次，原始计数与弹序表始终保持同一坐标系守恒。
func _apply_invert_seat(s: int) -> void:
	var t := _table_of(s)
	if not t.is_empty():
		t[0]["flipped"] = int(t[0]["flipped"]) + 1
	_table_sync_known(s)
	_table_infer(s)


## 弹序表：这一次装填里每一发（按打出的先后）的原始值、来源、被逆变器翻过几次。
func _table_of(s: int) -> Array:
	if not _shell_table.has(s):
		_shell_table[s] = []
	return _shell_table[s]


func _table_shift(s: int, delta: int) -> void:
	var t := _table_of(s)
	if delta <= 0:
		return
	if t.size() >= delta:
		_shell_table[s] = t.slice(delta)
	else:
		_shell_table[s] = []


func _table_set(s: int, pos: int, value: int, src: String) -> void:
	var t := _table_of(s)
	if pos < 0 or pos >= t.size():
		return
	t[pos]["value"] = value
	t[pos]["src"] = src
	_table_sync_known(s)


## 表里的值变化后，把它同步成这个座位 belief 里的 known（供内置策略与导出共用）。
func _table_sync_known(s: int) -> void:
	var b := _belief_of(s)
	var t := _table_of(s)
	var known := {}
	var src := {}
	for i in range(t.size()):
		var it: Dictionary = t[i]
		if int(it["value"]) != UNKNOWN:
			known[i] = int(it["value"])
			src[i] = String(it["src"])
	b["known"] = known
	_known_src[s] = src


## 让表长始终等于当前弹夹长度（异常时补 unknown / 截断，防止错位）。
func _table_align(s: int, n: int) -> void:
	var t := _table_of(s)
	while t.size() > n:
		t.remove_at(t.size() - 1)
	while t.size() < n:
		t.append({"value": UNKNOWN, "src": "", "flipped": 0})
	_table_sync_known(s)


## 剩余原始实弹全被标出来时，剩下的原始值必然是空包（反之亦然）——弹序表实时更新。
## 因 belief 的 live/blank 与表里的 value 统一为「装填时的原始属性」，即使当前弹被逆变器翻过也保持精确守恒。
func _table_infer(s: int) -> void:
	# 账目被漏看污染后，整段推断不可信：宁可不知道，也不要产出一个假的「必是空包」。
	# 自愈也一并跳过——它同样依赖被污染的计数，清了也只是把脏账换个花样。
	if bool(_unreliable.get(s, false)):
		return
	var t := _table_of(s)
	if t.is_empty():
		return
	var b := _belief_of(s)
	var live := int(b["live"])
	var blank := int(b["blank"])
	var known_live := 0
	var known_blank := 0
	var unknown := 0
	for it in t:
		match int(it["value"]):
			LIVE:
				known_live += 1
			BLANK:
				known_blank += 1
			_:
				unknown += 1
	# 自愈：表里已知数超过 belief 计数，说明 belief 被公开动作扣减后已与表脱节。
	# 保留 flipped 次数仅清空失真的 value/src，避免丢失已经观察到的逆变器翻转。
	if known_live > live or known_blank > blank:
		for x in t:
			x["value"] = UNKNOWN
			x["src"] = ""
		_table_sync_known(s)
		print("[DRV] ", _role(s).get("label"), "(s", s, ") 弹序表与 belief 计数矛盾，已清空已知弹位")
		return
	if unknown <= 0:
		return
	# 推断力：未知位太多时，低推断力的 Bot 不会主动把整条弹序补全。
	# 这不改变概率（_p_live_for 仍按配比算），只决定它敢不敢下「确定」注。
	# 于是同一手牌下，Inky 会说「下一发必是空包」，Clyde 还在一脸茫然。
	var ability := clampf(float(_persona(s).get("infer", 1.0)), 0.0, 1.0)
	if ability < 0.999:
		var max_unknown := int(round(1.0 + 11.0 * ability))
		if unknown > max_unknown:
			return
	# 只有当「未知位数恰好等于尚未标出的那一类」时才敢推断。
	# 用 >= 的话，一旦 live/blank 被校正循环削到 0，条件会恒真，
	# 把剩余未知位一律标成同一类（会输出假的「下一发确认」，实际打出相反结果）。
	if known_live == live and unknown == blank - known_blank:
		for it in t:
			if int(it["value"]) == UNKNOWN:
				it["value"] = BLANK
				it["src"] = "inference"
	elif known_blank == blank and unknown == live - known_live:
		for it in t:
			if int(it["value"]) == UNKNOWN:
				it["value"] = LIVE
				it["src"] = "inference"
	_table_sync_known(s)


## 实际打出的弹与表里记录（考虑翻转后）不符，说明中间的推断漂了：清空已知，回到纯概率。
func _table_calibrate(s: int, actual: int) -> void:
	var t := _table_of(s)
	if t.is_empty() or actual == UNKNOWN:
		return
	var it: Dictionary = t[0]
	var v := int(it["value"])
	if v == UNKNOWN:
		return
	var expected := v
	if int(it["flipped"]) % 2 == 1:
		expected = BLANK if v == LIVE else LIVE
	if expected != actual:
		for x in t:
			x["value"] = UNKNOWN
			x["src"] = ""
			x["flipped"] = 0
		_table_sync_known(s)
		_log_event("%s 弹序推断与实际不符，已清空已知弹位" % String(_role(s).get("label", "?")))


## 下一发的「实际」属性：原始值 + 逆变器翻转次数。
func _table_next_actual(s: int) -> int:
	var t := _table_of(s)
	if t.is_empty():
		return UNKNOWN
	var it: Dictionary = t[0]
	var v := int(it["value"])
	if v == UNKNOWN:
		return UNKNOWN
	if int(it["flipped"]) % 2 == 1:
		return BLANK if v == LIVE else LIVE
	return v


## 下一发的「实际」属性（合并 _known_at 的全实/全空兜底与逆变器翻转奇偶性），供所有决策函数统一使用。
func _actual_at0(s: int) -> int:
	var k0 := _known_at(s, 0)
	if k0 == UNKNOWN:
		return UNKNOWN
	var t := _table_of(s)
	if not t.is_empty() and int(t[0]["flipped"]) % 2 == 1:
		return BLANK if k0 == LIVE else LIVE
	return k0


## 判断座位 s 按自身信念弹序是否确信「剩余全部弹药均为实际空包」（已计入逆变器翻转奇偶性）。
func _believes_all_remaining_blank(s: int, shells_left: int) -> bool:
	if shells_left <= 0:
		return false
	var t := _table_of(s)
	for i in range(shells_left):
		var ki := _known_at(s, i)
		if ki == UNKNOWN:
			return false
		var flipped := (i < t.size()) and (int(t[i]["flipped"]) % 2 == 1)
		var actual := (BLANK if ki == LIVE else LIVE) if flipped else ki
		if actual != BLANK:
			return false
	return true


func _src_label(src: String) -> String:
	match src:
		"magnifier":
			return "放大镜看到"
		"phone":
			return "电话预告"
		"inference":
			return "推断"
		"inverted":
			return "逆变器后"
		_:
			return ""


func _belief_of(s: int) -> Dictionary:
	if not _belief.has(s):
		_belief[s] = {"live": 0, "blank": 0, "known": {}}
	return _belief[s]


func _known_at(s: int, offset: int) -> int:
	var b := _belief_of(s)
	var k: Dictionary = b["known"]
	if k.has(offset):
		return int(k[offset])
	# 账目被漏看污染过：承认自己记不清了，不再拿计数替自己下结论。
	# 这时只有 known 里的实物证据（放大镜 / 电话）还算数，其余一律 UNKNOWN。
	if bool(_unreliable.get(s, false)):
		return UNKNOWN
	var live := int(b["live"])
	var blank := int(b["blank"])
	if live + blank <= offset:
		return UNKNOWN
	if live <= 0 and blank > 0:
		return BLANK
	if blank <= 0 and live > 0:
		return LIVE
	return UNKNOWN


func _p_live_for(s: int) -> float:
	var actual0 := _actual_at0(s)
	if actual0 != UNKNOWN:
		return 1.0 if actual0 == LIVE else 0.0
	var t0 := _table_of(s)
	var flipped0 := (not t0.is_empty()) and (int(t0[0]["flipped"]) % 2 == 1)
	var b := _belief_of(s)
	var live := int(b["live"])
	var blank := int(b["blank"])
	var total := live + blank
	if total <= 0:
		return 0.5
	var known_live_later := 0
	var known_blank_later := 0
	var k: Dictionary = b["known"]
	for pos in k.keys():
		if int(pos) > 0:
			if int(k[pos]) == LIVE:
				known_live_later += 1
			else:
				known_blank_later += 1
	var rem_live := maxi(0, live - known_live_later)
	var rem_blank := maxi(0, blank - known_blank_later)
	var rem_total := rem_live + rem_blank
	var p := 0.5
	if rem_total <= 0:
		p = clampf(float(live) / float(total), 0.0, 1.0)
	else:
		p = clampf(float(rem_live) / float(rem_total), 0.0, 1.0)
	# 当前枪膛这一发即使未知，被逆变器翻过奇数次后实弹概率也要取反 (1 - p)
	if flipped0:
		p = clampf(1.0 - p, 0.0, 1.0)
	# 账目被漏看污染过：这份比例只能当参考，不许输出 0/1 这种「确定」结论。
	# 往 0.5 收 35%，让它保留一点「我也拿不准」的余地。
	if bool(_unreliable.get(s, false)):
		p = clampf(0.5 + (p - 0.5) * 0.65, 0.05, 0.95)
	return p


func _on_round_changed(new_round: int) -> void:
	_prev_round_idx = new_round
	_sync_nametags()
	_init_beliefs(0, 0)
	_round_loaded = {"live": 0, "blank": 0}
	_ejected_live = 0
	_ejected_blank = 0
	_chamber_flips = 0
	_waiting_round_load = true
	_prev_loading = false
	_hurt_by.clear()
	_focus_by_seat.clear()
	_focus_tick.clear()
	_prev_hp.clear()
	_prev_jammed.clear()
	_prev_jam_checked.clear()
	_pending_info.clear()
	_pending_secondary.clear()
	_phone_used_this_shot = false
	_inverted_this_shot = false
	_remote_used_this_shot = false
	_prev_len = -1
	_prev_seq0 = ""
	_load_seq = 0
	_load_pending_at = 0
	_eject_pending_socket = -1
	_eject_pending_kind = ""
	_eject_pending_at = 0
	_eject_pending_seq = 0
	_last_eject_sig = ""
	_last_eject_at = 0
	_pickup_wait_since = 0
	_prev_fp_has_turn = false
	_fp_turn_ready_at = 0
	_agent_last_result = {}
	_agent_just_died = false
	_agent_turn_key = ""
	_agent_deadline = 0
	_agent_state_last = ""
	_agent_plan.clear()
	_agent_game_over_sent = false
	_log_event("—— 进入第 %d 场（共 %d 场）——" % [new_round + 1, _hud_total_rounds()])
	print("[DRV] 进入第 ", new_round + 1, " 回合，重置局内状态")


func _on_inverter_observed() -> void:
	# 原版肾上腺素偷走逆变器会当场发动 ChangeGameStateWithItem(9) 翻转枪膛内子弹并销毁实例，
	# 因此任何正常对局期间的逆变器计数下降都是真正的翻转（跨场次清桌由 _waiting_round_load 屏蔽）。
	_inverted_this_shot = true
	_chamber_flips += 1
	# 逆变器不是「驱动替所有人记一笔」，而是各自看到、各自翻各自的表。
	# 使用者必然知道（自己扣的），旁观者按 aware 概率——走神的人会以为那一发没被翻过。
	var ev := {"kind": "invert", "actor": int(game_state.get("MAIN_active_current_turn_socket"))}
	for s in _active_seats:
		_observe_seat(int(s), ev)


func _track() -> void:
	var round_idx := int(game_state.get("MAIN_active_round_index"))
	if round_idx != _prev_round_idx and round_idx >= 0:
		_on_round_changed(round_idx)

	# 场次结束：记下这一场谁活到最后（结算瞬间通常只剩一个存活者）
	var round_over := bool(game_state.get("MAIN_running_win_routine"))
	if round_over and not _prev_winning:
		var winner := -1
		var survivors = handler.get("instance_property_array")
		if survivors is Array:
			for q in survivors:
				if is_instance_valid(q) and int(q.health_current) > 0:
					winner = int(q.socket_number)
					break
		_last_winner = winner
		var rn := int(game_state.get("MAIN_active_round_index")) + 1
		if winner >= 0:
			_log_event("第 %d 场结束：%s 获胜" % [rn, String(_role(winner).get("label", "?"))])
		else:
			_log_event("第 %d 场结束：无人存活" % rn)
	_prev_winning = round_over

	var grabbing := bool(game_state.get("MAIN_item_grabbing_in_progress"))
	var loading := bool(game_state.get("MAIN_shotgun_loading_in_progress"))
	var winning := bool(game_state.get("MAIN_running_win_routine"))

	var global_counts = game_state.get("global_item_count_on_table_by_id")
	var cur_inv := -1
	if global_counts is Array and ITEM_INVERTER < global_counts.size():
		cur_inv = int(global_counts[ITEM_INVERTER])

	# 跨场次残留保护：原版进入新场次后直到首轮 MainRoutine_LoadShotgun() 之前，
	# MAIN_active_sequence_dict 仍保留上一场残余弹夹，且 ClearUserInventories 会清零桌面道具计数。
	# 在真正进入本场装填前，只同步逆变器基线计数，绝不把残余弹夹当成新装填或触发幽灵逆变器。
	if _waiting_round_load:
		if cur_inv >= 0:
			_prev_inverter_total = cur_inv
		var cur_turn_p = _seat_by_socket(int(game_state.get("MAIN_active_current_turn_socket")))
		var already_playing := (not winning) and (not grabbing) and is_instance_valid(cur_turn_p) and bool(cur_turn_p.get("has_turn"))
		if loading or already_playing:
			_waiting_round_load = false
			_prev_len = -1
			_prev_seq0 = ""
		else:
			_prev_loading = loading
			return

	# 观测全局逆变器消耗（含肾上腺素当场偷取发动的逆变器）
	if cur_inv >= 0:
		if cur_inv < _prev_inverter_total and _prev_len > 0 and not grabbing and not loading and not winning:
			for _k in range(_prev_inverter_total - cur_inv):
				_on_inverter_observed()
		_prev_inverter_total = cur_inv

	# 捕捉装填阶段上升沿：即使本轮未打空就重装（n <= _prev_len），也能可靠识别为新装填而非退弹
	var loading_started := loading and not _prev_loading
	_prev_loading = loading
	if loading_started:
		_prev_len = -1
		_prev_seq0 = ""

	var dict = game_state.get("MAIN_active_sequence_dict")
	if not (dict is Dictionary):
		return
	var seq = dict.get("sequence_in_shotgun")
	if not (seq is Array):
		return
	var n: int = seq.size()
	# 上一帧的弹夹首发，就是这一帧被打出或退掉的那一发。
	# 这比轮询 MAIN_shell_to_eject / MAIN_shooter_shell 可靠得多：
	# 那两个字段在打出后会有一段时间还挂着上一发的值，
	# 一旦读成残留，belief 就被灌进一个错误的弹种，后面全会跟着错。
	var seq0_prev := _prev_seq0
	_prev_seq0 = String(seq[0]) if n > 0 else ""

	# 新装填：仅从公开的配比包重置各座位 Belief
	if _prev_len < 0 or n > _prev_len:
		# 装填瞬间弹夹可能先被清空（n=0）再填满，别把 0 发当成一轮装填。
		if n <= 0:
			return
		var send = game_state.get("MAIN_active_sequence_dict_send")
		var live := 0
		var blank := 0
		if send is Dictionary:
			var arr = send.get("sequence", [])
			if arr is Array:
				for b in arr:
					if String(b) == "live":
						live += 1
					else:
						blank += 1
		# 公开配比包可能还没到齐（live+blank != 弹夹长度）。这时不能初始化 belief：
		# 半成品配比会让 live/blank 从错误起点开始，而 n 之后不会再增大，错误会固化。
		# 不推进 _prev_len，下一帧配比到齐后再初始化。
		if live + blank != n:
			if _load_pending_at == 0:
				_load_pending_at = _now()
			# 兜底：等 3 秒还没到齐（版本差异/字段缺失），就按现有计数初始化，
			# 宁可配比略有偏差，也不能让整局 belief 停在上一轮。
			if _now() - _load_pending_at < 3000:
				return
			print("[DRV] 公开配比包 3 秒未到齐，按现有计数初始化：", live, " 实 / ", blank, " 空（弹夹 ", n, "）")
		_load_pending_at = 0
		# 装填配比是桌面上的公开大字：这一条对所有座位同源，是「公平的」起点。
		# 从这里往后每开一枪，都只推给各座位自己的观察管线，信念才开始分叉。
		var load_ev := {"kind": "load", "live": live, "blank": blank, "n": n}
		for s in _active_seats:
			_observe_seat(int(s), load_ev)
		_round_loaded = {"live": live, "blank": blank}
		_ejected_live = 0
		_ejected_blank = 0
		_chamber_flips = 0
		_load_seq += 1
		_log_event(
			"第 %d 场 · 第 %d 轮装填：%d 实 %d 空" % [
				int(game_state.get("MAIN_active_round_index")) + 1, _load_seq, live, blank,
			]
		)
		_phone_used_this_shot = false
		_inverted_this_shot = false
		_remote_used_this_shot = false
		_pending_info.clear()
		_agent_plan.clear()
		_prev_len = n
		return

	# 打掉或啤酒退掉了一发：使用同时覆盖开枪与啤酒的公开字段 MAIN_shell_to_eject
	if n < _prev_len:
		# 首选「上一帧的弹夹首发」：原版逆变器直接修改 sequence_in_shotgun[0]，因此它是含翻转的权威实时值，
		# 绝不能被初始装填配比上限推翻。仅在上一帧未记到首发而回退到滞后字段时，才按原始弹种做配比兜底。
		var shell := seq0_prev
		var from_fallback := false
		if shell != "live" and shell != "blank":
			from_fallback = true
			shell = String(game_state.get("MAIN_shell_to_eject"))
			if shell != "live" and shell != "blank":
				shell = String(game_state.get("MAIN_shooter_shell"))
		var flipped_global := (_chamber_flips % 2) == 1
		var loaded_total := int(_round_loaded.get("live", 0)) + int(_round_loaded.get("blank", 0))
		if from_fallback and loaded_total > 0 and (shell == "live" or shell == "blank"):
			var orig_chk := ("blank" if shell == "live" else "live") if flipped_global else shell
			if orig_chk == "live" and int(_ejected_live) >= int(_round_loaded.get("live", 0)):
				print("[DRV] 原始实弹数已到装填上限，回退字段按翻转前空包修正（读到的是残留值）")
				shell = "live" if flipped_global else "blank"
			elif orig_chk == "blank" and int(_ejected_blank) >= int(_round_loaded.get("blank", 0)):
				print("[DRV] 原始空包数已到装填上限，回退字段按翻转前实弹修正（读到的是残留值）")
				shell = "blank" if flipped_global else "live"
		if shell == "live" or shell == "blank":
			var orig_ejected := ("blank" if shell == "live" else "live") if flipped_global else shell
			if orig_ejected == "live":
				_ejected_live += 1
			else:
				_ejected_blank += 1
		# 开枪/退弹的人就是当前回合的人。人类玩家走原版 UI 发包，驱动拦不到请求包，
		# 只盯 _shot_socket 的话人类打出的每一发都会被记成「有人」。
		var actor_socket := int(game_state.get("MAIN_active_current_turn_socket"))
		if actor_socket < 0:
			actor_socket = _shot_socket
		# 用「待确认的驱动动作」而不是时间窗判断这发是不是驱动自己打的：
		# 慢动画/掉帧时 2 秒窗口会漏判，而动作本身只应该消费一次。
		var from_driver := _eject_pending_socket == actor_socket and _eject_pending_kind != "" and _now() - _eject_pending_at < 8000
		var pending_kind := _eject_pending_kind
		var pending_seq := _eject_pending_seq
		if from_driver:
			_eject_pending_socket = -1
			_eject_pending_kind = ""
			_eject_pending_at = 0
			_eject_pending_seq = 0
		if shell == "live" or shell == "blank":
			var shell_cn := "实弹" if shell == "live" else "空包"
			var actor := "有人"
			if actor_socket >= 0:
				actor = String(_role(actor_socket).get("label", "有人"))
			var src_of_eject := ""
			if actor_socket == _agent_seat:
				var t0 := _table_of(_agent_seat)
				if not t0.is_empty():
					src_of_eject = String(t0[0]["src"])
			var src_note := _src_label(src_of_eject)
			# 同一发偶尔会被重复检测到，按签名+时间去重，免得流水里出现两条一样的记录
			var sig := "%s|%s|%d" % [actor, shell, n]
			if sig != _last_eject_sig or _now() - _last_eject_at >= 1200:
				_last_eject_sig = sig
				_last_eject_at = _now()
				if from_driver and pending_kind == "beer":
					_log_event(
						"%s 喝啤酒，退掉一发%s%s" % [
							actor, shell_cn, ("（" + src_note + "）") if src_note != "" else "",
						]
					)
				elif src_note != "":
					_log_event("%s 打出 %s（%s）" % [actor, shell_cn, src_note])
				else:
					_log_event("%s 打出 %s" % [actor, shell_cn])
			if actor_socket == _agent_seat:
				_agent_last_result = {
					"action": "beer" if pending_kind == "beer" else "shoot",
					"shell": shell,
					"shell_cn": shell_cn,
					"source": src_of_eject,
					"action_seq": pending_seq if from_driver else _agent_seq,
				}
		var delta_n := _prev_len - n
		var actual := LIVE if shell == "live" else (BLANK if shell == "blank" else UNKNOWN)
		# 把「这一发是谁打给谁的」固定下来，随后 hp 变化时用它归属伤害
		_eject_by = actor_socket
		# 只有驱动自己发起的那一枪才知道打的是谁；人类打的枪目标未知，留 -1 交给伤害归属兜底
		_eject_target = _shot_target if from_driver else -1
		# 人类打出的实弹在 RemoveFirstShellFromSequence 前已扣减受害者血量，顺手识别中枪当事人
		var obs_target := _eject_target
		if obs_target < 0 and shell == "live":
			var hit_arr = handler.get("instance_property_array")
			if hit_arr is Array:
				for hq in hit_arr:
					if is_instance_valid(hq):
						var hs := int(hq.socket_number)
						var hhp := int(hq.health_current)
						if hhp <= 20 and _prev_hp.has(hs) and hhp < int(_prev_hp[hs]):
							obs_target = hs
							break
		_eject_at = _now()
		# 这一发交给每个座位自己「看」：看清了就精确扣自己那份配比，
		# 走神了只能按自己的后验猜——于是不同座位从这里开始各记各的账。
		# 校准只发生在看清 + 驱动自己打出的那一发（人类发包可能读到上一发的残留值）。
		var eject_ev := {
			"kind": "eject",
			"shell": shell,
			"delta": delta_n,
			"n": n,
			"actual": actual,
			"from_driver": from_driver,
			"actor": actor_socket,
			"target": obs_target,
		}
		for s in _active_seats:
			_observe_seat(int(s), eject_ev)
		_phone_used_this_shot = false
		_inverted_this_shot = false
		_remote_used_this_shot = false
		_chamber_flips = 0
		_pending_info.clear()
		_prev_len = n

	# 处理合法的私密侦察结果（放大镜 / 一次性电话）
	if not _pending_info.is_empty():
		var now := _now()
		if now > int(_pending_info.get("deadline", 0)):
			_pending_info.clear()
		else:
			var s := int(_pending_info.get("seat", -1))
			var kind := String(_pending_info.get("kind", ""))
			var from_steal := bool(_pending_info.get("steal", false))
			var seat = _seat_by_socket(s)
			var iid := ITEM_MAGNIFIER if kind == "magnifier" else ITEM_PHONE
			var consumed := false
			if from_steal:
				var ts := int(_pending_info.get("target_seat", -1))
				var tg := int(_pending_info.get("target_grid", -1))
				# 仅当目标格子里的道具确实被原版移除消费时才读取侦察结果，防止偷窃包被拒时白嫖
				if ts >= 0 and tg >= 0:
					consumed = not _is_valid_main_slot(ts, tg, iid)
				else:
					consumed = true
			elif is_instance_valid(seat):
				if _count(seat, iid) < int(_pending_info.get("before", 0)):
					consumed = true
			if consumed:
				if kind == "magnifier" and n > 0:
					var val := LIVE if String(seq[0]) == "live" else BLANK
					# 放大镜看到的是当前实际弹种；若该发之前已被本座位记过奇数次翻转，
					# 存入弹序表（原始值坐标系）时需取反还原，避免 _table_next_actual 再次翻转。
					var ts_tbl := _table_of(s)
					var flipped0 := (not ts_tbl.is_empty()) and (int(ts_tbl[0]["flipped"]) % 2 == 1)
					var orig_val := (BLANK if val == LIVE else LIVE) if flipped0 else val
					_table_set(s, 0, orig_val, "magnifier")
					_table_infer(s)
					print("[DRV] ", _role(s).get("label"), "(s", s, ") 放大镜确认当前弹=", "实弹" if val == LIVE else "空包")
					_note("%s 放大镜确认：当前是%s" % [_role(s).get("label"), "实弹" if val == LIVE else "空包"])
				elif kind == "phone":
					var v_idx := int(game_state.get("MAIN_phone_verbal_index"))
					var v_shell := String(game_state.get("MAIN_phone_verbal_shell"))
					var offset := v_idx - 1
					if offset >= 0 and offset < n and (v_shell == "live" or v_shell == "blank"):
						var val := LIVE if v_shell == "live" else BLANK
						var ts_tbl := _table_of(s)
						var flipped_off := (offset < ts_tbl.size()) and (int(ts_tbl[offset]["flipped"]) % 2 == 1)
						var orig_val := (BLANK if val == LIVE else LIVE) if flipped_off else val
						_table_set(s, offset, orig_val, "phone")
						_table_infer(s)
						print("[DRV] ", _role(s).get("label"), "(s", s, ") 电话得知第 ", v_idx, " 发=", "实弹" if val == LIVE else "空包")
						_note("%s 电话得知：第 %d 发是%s" % [_role(s).get("label"), v_idx, "实弹" if val == LIVE else "空包"])
					else:
						print("[DRV] ", _role(s).get("label"), "(s", s, ") 电话未获知信息（剩余不足 3 发）")
						_note("%s 一次性电话：真不幸，剩余不足 3 发，未获知弹序" % _role(s).get("label"))
				_pending_info.clear()


func _track_hp() -> void:
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return
	var shooter := int(game_state.get("MAIN_active_current_turn_socket"))
	for p in arr:
		if not is_instance_valid(p):
			continue
		var s := int(p.socket_number)
		var hp := int(p.health_current)
		if hp > 20:
			continue  # 跳过初始 100 占位值
		var prev := int(_prev_hp.get(s, hp))
		if s == _agent_seat:
			if hp <= 0 and prev > 0:
				_agent_just_died = true
				_log_event("你倒下了，等这一场结算")
			elif hp > 0 and prev <= 0:
				_agent_just_died = false
				_log_event("你复活了，新一场开始")
		if hp < prev:
			var src := "挨了一枪"
			if _eject_by >= 0 and _now() - _eject_at < 2500 and (_eject_target == s or _eject_target < 0):
				src = "被 %s 打中" % String(_role(_eject_by).get("label", "?"))
			elif _shot_target == s and _shot_socket >= 0 and _now() - _shot_at < 2500:
				src = "被 %s 打中" % String(_role(_shot_socket).get("label", "?"))
			_log_event("%s 受到 %d 点伤害（%d→%d，%s）" % [
				String(_role(s).get("label", "?")), prev - hp, prev, hp, src,
			])
			if shooter != s and _active_seats.has(shooter):
				if not _hurt_by.has(s):
					_hurt_by[s] = {}
				var m: Dictionary = _hurt_by[s]
				m[shooter] = int(m.get(shooter, 0)) + (prev - hp)
		_prev_hp[s] = hp
		var jammed := bool(p.get("is_jammed"))
		var jam_checked := bool(p.get("jammer_checked"))
		if _prev_jammed.has(s) and bool(_prev_jammed[s]) != jammed:
			_log_event("%s %s" % [
				String(_role(s).get("label", "?")),
				"被干扰，下个回合跳过" if jammed else "干扰解除",
			])
		elif jammed and _prev_jam_checked.has(s) and (not bool(_prev_jam_checked[s])) and jam_checked:
			_log_event("%s 被干扰跳过本回合（下轮恢复行动）" % String(_role(s).get("label", "?")))
		_prev_jammed[s] = jammed
		_prev_jam_checked[s] = jam_checked


## 维护主视角（is_active）的回合权限门控：
## 1. 非人类控制主视角时维持 major_permission_enabled=false，隔离窗口鼠标误点；
## 2. 捕捉 has_turn 上升沿，等待原版 PassTurn -> GiveTurnPermissions 0.3s 协程落地，防权限反写。
func _track_fp_turn_ready() -> void:
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return
	var now := _now()
	for p in arr:
		if not is_instance_valid(p) or not bool(p.get("is_active")):
			continue
		var s := int(p.socket_number)
		var is_human := String(_role(s).get("role")) == "human"
		if not is_human and bool(p.get("major_permission_enabled")):
			p.set("major_permission_enabled", false)
		var has_t := bool(p.get("has_turn"))
		if has_t and not _prev_fp_has_turn:
			_fp_turn_ready_at = now + 360
		elif not has_t:
			_fp_turn_ready_at = 0
		_prev_fp_has_turn = has_t
		return


func _is_first_person_turn_ready(p, now: int) -> bool:
	if not is_instance_valid(p) or not bool(p.get("is_active")):
		return true
	return now >= _fp_turn_ready_at


# ---------------------------------------------------------------- 主循环
func _process(delta: float) -> void:
	if not is_instance_valid(game_state) or not is_instance_valid(handler) or not is_instance_valid(packets):
		# 场景已经拆了，但整局结束的票还没发出去，这里补一张
		if _agent_enabled and not _agent_game_over_sent:
			_agent_game_over_sent = true
			_agent_emit_game_over()
		set_process(false)
		return
	_track()
	_track_hp()
	_track_fp_turn_ready()
	# 整局打完时给外部一张「结束」票据，否则 wait 只能干等到超时（放在 _track_hp 之后以便带上最后一枪伤害）
	if _agent_enabled and not _agent_game_over_sent and _agent_game_over():
		_agent_game_over_sent = true
		_agent_emit_game_over()
	_sync_outro_names()
	_drive_grabbing()
	_drive_secondary()
	_drive_shotgun()
	if _agent_enabled:
		# 回合结束、或弹夹打空进入抓道具/重装/结算阶段（空包打自己清空弹夹时 current_turn 不会变！）时，
		# 必须立即作废残余计划，避免新弹夹刚装填完毕就按旧计划盲开枪。
		if not _agent_plan.is_empty():
			var plan_stale := (
				int(game_state.get("MAIN_active_current_turn_socket")) != _agent_seat
				or bool(game_state.get("MAIN_item_grabbing_in_progress"))
				or bool(game_state.get("MAIN_shotgun_loading_in_progress"))
				or bool(game_state.get("MAIN_running_win_routine"))
				or _current_shells_left() <= 0
			)
			if plan_stale:
				print("[DRV] 回合/阶段切换，清掉 agent 剩余计划 ", _agent_plan.size(), " 步")
				_agent_plan.clear()
		_agent_watch_t += delta
		if _agent_watch_t >= 0.4:
			_agent_watch_t = 0.0
			_agent_watch_tick(_now())
	if _hud_active:
		_hud_refresh_t += delta
		if _hud_refresh_t >= 0.2:
			_hud_refresh_t = 0.0
			_write_hud_state(false)
	_log_t += delta
	if _log_t > 2.0:
		_log_t = 0.0
		_heartbeat()


func _unhandled_input(event: InputEvent) -> void:
	if not _hud_active:
		return
	if event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_H:
		_hud_user_hidden = not _hud_user_hidden
		_write_hud_state(true)
		get_viewport().set_input_as_handled()


func _drive_grabbing() -> void:
	var now := _now()
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return
	var anyone_holding := false
	for q in arr:
		if is_instance_valid(q) and bool(q.get("is_grabbing_items")) and bool(q.get("is_holding_item_to_place")):
			anyone_holding = true
			break
	var need_finish_check := false
	for p in arr:
		if not is_instance_valid(p):
			continue
		var s := int(p.socket_number)
		if not bool(p.get("is_grabbing_items")):
			_grab_seen[s] = false
			continue
		if String(_role(s).get("role")) == "human":
			continue
		# 刚进入抓取阶段：先停一拍，等开箱动画播完再伸手
		if not bool(_grab_seen.get(s, false)):
			_grab_seen[s] = true
			_seat_gate[s] = now + _pace_ms("grab")
			continue
		if now < int(_seat_gate.get(s, 0)):
			continue
		var is_act := bool(p.get("is_active"))
		var im = p.get("item_manager")
		if bool(p.get("is_holding_item_to_place")):
			var gi := _first_empty_grid(p)
			if gi >= 0:
				if is_act and is_instance_valid(im) and im.has_method("PlaceItemRequest"):
					var cols = im.get("intbranch_grid_colliders")
					if cols is Array and gi < cols.size() and is_instance_valid(cols[gi]) and not bool(cols[gi].get("interactionAllowed")):
						continue
					im.PlaceItemRequest(gi)
				else:
					packets.PipeData({
						"packet category": "MP_PacketVerification",
						"packet alias": "place item request",
						"sent_from": "client",
						"packet_id": 19,
						"sent_from_socket": s,
						"local_grid_index": gi,
					})
			else:
				if is_instance_valid(im) and im.has_method("EndItemGrabbingDefault"):
					im.EndItemGrabbingDefault()
				else:
					p.set("is_grabbing_items", false)
				p.set("is_holding_item_to_place", false)
				need_finish_check = true
			_seat_gate[s] = now + _pace_ms("grab")
		else:
			if _first_empty_grid(p) < 0 or game_state.GetItemToGrab(p, false) == null:
				# 仅当全桌无人持物待放时，才合法收尾自己的抓取并触发全员完成检查；
				# 否则等持物者放下后由原版 sockets_ending_item_grabbing 同步收箱，避免提前装弹或残留 is_grabbing_items=true 卡死。
				if not anyone_holding:
					if is_instance_valid(im) and im.has_method("EndItemGrabbingAfterNonEligible"):
						im.EndItemGrabbingAfterNonEligible()
					else:
						p.set("is_grabbing_items", false)
					need_finish_check = true
				_seat_gate[s] = now + _pace_ms("grab")
				continue
			if is_act and is_instance_valid(im) and im.has_method("GrabItemRequest"):
				var intake = im.get("intbranch_intake")
				if is_instance_valid(intake) and not bool(intake.get("interactionAllowed")):
					continue
				im.GrabItemRequest()
			else:
				packets.PipeData({
					"packet category": "MP_PacketVerification",
					"packet alias": "grab item request",
					"sent_from": "client",
					"packet_id": 17,
					"sent_from_socket": s,
				})
			_seat_gate[s] = now + _pace_ms("grab")
	if need_finish_check and bool(game_state.get("MAIN_item_grabbing_in_progress")):
		game_state.CheckIfItemGrabbingFinishedForAllUsers()


func _use_item(s: int, item_id: int, what: String) -> bool:
	var p = _seat_by_socket(s)
	if not is_instance_valid(p):
		return false
	var gi := _grid_of(p, item_id)
	if gi < 0:
		return false
	packets.PipeData({
		"packet category": "MP_PacketVerification",
		"packet alias": "interact with item request",
		"sent_from": "client",
		"packet_id": 22,
		"item_socket_number": s,
		"local_grid_index": gi,
		"item_id": item_id,
		"stealing_item": false,
		"sent_from_socket": s,
	})
	print("[DRV] ", _role(s).get("label"), "(s", s, ") 使用 ", what, " (格", gi, ")")
	if item_id == ITEM_BEER:
		var beer_now := _now()
		_shot_kind = "beer"
		_shot_socket = s
		_shot_at = beer_now
		_eject_pending_socket = s
		_eject_pending_kind = "beer"
		_eject_pending_at = beer_now
		_eject_pending_seq = _agent_seq if s == _agent_seat else 0
	if item_id != ITEM_JAMMER and item_id != ITEM_ADRENALINE:
		_note("%s 使用%s" % [_role(s).get("label"), what])
	return true


# ---------------------------------------------------------------- 决策
func _drive_shotgun() -> void:
	if bool(game_state.get("MAIN_shotgun_loading_in_progress")):
		return
	if bool(game_state.get("MAIN_running_win_routine")):
		return
	if bool(game_state.get("MAIN_item_grabbing_in_progress")):
		return
	if not _pending_secondary.is_empty():
		return

	var t := int(game_state.get("MAIN_active_current_turn_socket"))
	if t < 0 or t >= 4:
		return
	if String(_role(t).get("role")) == "human":
		return
	var now := _now()
	if now < _action_gate:
		return
	var p = _seat_by_socket(t)
	if not is_instance_valid(p):
		return
	if int(p.health_current) <= 0 or not bool(p.get("has_turn")):
		return
	if not _is_first_person_turn_ready(p, now):
		return
	if bool(p.get("is_grabbing_items")):
		return
	# 注意：原版 is_shooting 一经开枪永不复位，is_on_secondary_interaction 拾枪时为 true，
	# 因此绝不能用这两个标志拦截，只拦截真正维护复位的两步道具标志。
	if bool(p.get("is_viewing_jammer")) or bool(p.get("is_stealing_item")):
		return

	var seq_dict = game_state.get("MAIN_active_sequence_dict")
	if not (seq_dict is Dictionary):
		return
	var seq = seq_dict.get("sequence_in_shotgun")
	if not (seq is Array) or seq.is_empty():
		return
	var shells_left: int = seq.size()

	var persona := _persona(t)
	var hp := int(p.health_current)
	var max_hp := _max_hp_of(p)
	var plive := _p_live_for(t)
	# 决策统一基于「当前实际弹种」（已计入逆变器翻转），避免被翻转后的已知弹误判锯枪/自伤
	var actual0 := _actual_at0(t)

	# 主视角交给外部 agent 时，这里不再自己拍板，改为等外部指令（超时回退内置策略）
	if String(_role(t).get("role")) == "agent":
		_drive_agent_turn(t, p, now, plive, actual0, int(_focus_by_seat.get(t, -1)), shells_left)
		return

	# 确认当前为空包时即将打自己，不刷「锁定目标」事件流水
	var log_focus := (actual0 != BLANK) and (plive > 0.001)
	var focus := _update_focus(t, now, log_focus)
	_bot_turn(t, p, persona, plive, actual0, focus, hp, max_hp, shells_left, now)


## 场上仅剩 1 名存活对手且本枪确定实弹、凭借现有伤害或自持手锯即可直接击杀获胜
func _can_win_this_shot(t: int, p, plive: float, actual0: int) -> bool:
	var sure_live := (actual0 == LIVE) or (plive >= 0.999)
	if not sure_live:
		return false
	var alive := _alive_sockets()
	if alive.size() != 2:
		return false
	var opp_s := int(alive[0]) if int(alive[1]) == t else int(alive[1])
	if opp_s == t:
		return false
	var opp = _seat_by_socket(opp_s)
	if not is_instance_valid(opp):
		return false
	var opp_hp := int(opp.health_current)
	if opp_hp <= 0 or opp_hp > 20:
		return false
	if opp_hp <= 1:
		return true
	return opp_hp <= 2 and (bool(game_state.get("MAIN_barrel_sawed_off")) or _count(p, ITEM_HANDSAW) > 0)


## 内置策略：七个问题依次问，任何一个是就立刻出手，否则拾枪。
func _bot_turn(t: int, p, persona: Dictionary, plive: float, actual0: int, focus: int, hp: int, max_hp: int, shells_left: int, now: int) -> void:
	if bool(p.get("is_holding_shotgun")):
		_strike(t, p, persona, plive, actual0, focus)
		return

	# 0. 本枪即可稳杀唯一剩余对手赢下本场：跳过回血/侦察/控制/偷窃，直奔手锯（若需2伤）与开火
	if _can_win_this_shot(t, p, plive, actual0):
		if _try_handsaw(t, p, persona, plive, actual0, focus):
			_action_gate = now + _pace_ms("action")
			return
		_strike(t, p, persona, plive, actual0, focus)
		return

	# 1. 自保回血（香烟）
	if _try_survive(t, p, persona, hp, max_hp):
		_action_gate = now + _pace_ms("action")
		return

	# 2. 信息侦察（放大镜 / 一次性电话）
	if _try_scout(t, p, persona, plive, actual0, shells_left):
		_action_gate = now + _pace_ms("action")
		return

	# 3. 逆变器（化确定空包为必中实弹）
	if _try_inverter(t, p, persona, plive, actual0, shells_left, focus):
		_action_gate = now + _pace_ms("action")
		return

	# 4. 啤酒（未知高风险时安全退弹压缩未知空间）
	if _try_beer(t, p, persona, plive, actual0, shells_left):
		_action_gate = now + _pace_ms("action")
		return

	# 5. 干扰器 / 遥控器 / 肾上腺素（控制与资源掠夺）
	if _try_disrupt(t, p, persona, plive, actual0, hp, max_hp, shells_left, focus):
		_action_gate = now + _pace_ms("action")
		return

	# 6. 手锯（确定或大概率实弹时加伤）
	if _try_handsaw(t, p, persona, plive, actual0, focus):
		_action_gate = now + _pace_ms("action")
		return

	# 7. 拾枪与开枪
	_strike(t, p, persona, plive, actual0, focus)


# ---------------------------------------------------------------- 外部 agent 接管
## 道具的英文短名 <-> 游戏内 item_id，供外部 agent 用可读的名字下指令。
const AGENT_ITEM_NAMES := {
	1: "handsaw", 2: "magnifier", 3: "jammer", 4: "cigarettes", 5: "beer",
	6: "phone", 8: "adrenaline", 9: "inverter", 10: "remote",
}
const AGENT_ITEM_IDS := {
	"handsaw": 1, "saw": 1,
	"magnifier": 2, "glass": 2,
	"jammer": 3, "injector_jam": 3,
	"cigarettes": 4, "cigarette": 4, "smoke": 4,
	"beer": 5, "eject": 5,
	"phone": 6,
	"adrenaline": 8, "adrenalin": 8,
	"inverter": 9, "flip": 9,
	"remote": 10,
}


## 0 号位（is_active）拾枪后需等 PickupShotgun_FirstPerson 的 1.55s 协程开启 look_manager.checking，
## 避免 fast 档抢跑导致协程醒来反写镜头和残留瞄准 UI（超过 4 秒则放行防卡死）。
func _is_first_person_shoot_ready(p, now: int) -> bool:
	if not bool(p.get("is_active")) or not bool(p.get("is_holding_shotgun")):
		_pickup_wait_since = 0
		return true
	var lm = p.get("look_manager")
	if is_instance_valid(lm) and bool(lm.get("checking")):
		_pickup_wait_since = 0
		return true
	if _pickup_wait_since == 0:
		_pickup_wait_since = now
	return (now - _pickup_wait_since) >= 4000


## 轮到外部 agent 的座位：先校验局面指纹递增 seq，再收动作或维持观察；超时就交回内置策略，绝不卡桌。
func _drive_agent_turn(t: int, p, now: int, plive: float, actual0: int, focus: int, shells_left: int) -> void:
	# 主视角刚拾枪还在播 1.55s 举枪动画时，先推观察（ready_in_ms > 0）并等待瞄准界面就绪
	if not _is_first_person_turn_ready(p, now) or not _is_first_person_shoot_ready(p, now):
		_agent_publish(t, p, plive, _known_at(t, 0), focus, shells_left, now)
		return

	if not _agent_plan.is_empty():
		_agent_run_plan_step(t, p, now)
		return

	# 必须在 _agent_consume_action 之前刷新 seq：防止空包打自己或切回合首帧误消费上一手旧动作
	var key := _agent_turn_key_of(t, p, actual0, shells_left)
	if key != _agent_turn_key:
		_agent_turn_key = key
		_agent_seq += 1
		_agent_deadline = now + _agent_timeout_ms
		_agent_state_last = ""
		print("[DRV] agent 第 ", _agent_seq, " 手：已写出观察，等待外部决策")

	if _agent_consume_action(t, p, now):
		return

	if now > _agent_deadline:
		print("[DRV] agent 超时未动作，回退内置策略")
		_agent_deadline = now + _agent_timeout_ms
		_agent_turn_key = ""
		var fb_focus := _update_focus(t, now, (actual0 != BLANK) and (plive > 0.001))
		_bot_turn(
			t, p, _persona(t), plive, actual0, fb_focus, int(p.health_current),
			_max_hp_of(p), shells_left, now
		)
		return

	_agent_publish(t, p, plive, _known_at(t, 0), focus, shells_left, now)


func _agent_turn_key_of(t: int, p, actual0: int, shells_left: int) -> String:
	var tbl := _table_of(t)
	var flip0 := int(tbl[0]["flipped"]) % 2 if not tbl.is_empty() else 0
	return "%d|%d|%d|%d|%d|%d|%d|%d" % [
		int(game_state.get("MAIN_active_round_index")),
		shells_left,
		int(p.health_current),
		_inventory_used_count(p),
		1 if bool(p.get("is_holding_shotgun")) else 0,
		actual0,
		flip0,
		1 if bool(game_state.get("MAIN_barrel_sawed_off")) else 0,
	]


## 读取并执行外部动作；返回 true 表示这一手已经处理过（无论成功还是报错）。
func _agent_consume_action(t: int, p, now: int) -> bool:
	if not _agent_enabled or _agent_action_path == "":
		return false
	if not FileAccess.file_exists(_agent_action_path):
		return false
	var raw := FileAccess.get_file_as_string(_agent_action_path)
	if raw.strip_edges() == "":
		return false
	var d = JSON.parse_string(raw)
	if not (d is Dictionary):
		return false
	if String(d.get("status", "pending")) != "pending":
		return false
	var seq := int(d.get("seq", -1))
	if seq != _agent_seq:
		d["status"] = "stale"
		d["result"] = {"ok": false, "error": "观察已过期（当前 seq=%d），请重新读取观察" % _agent_seq}
		_agent_write_json(_agent_action_path, JSON.stringify(d))
		print("[DRV] agent 动作 seq=", seq, " 与当前 ", _agent_seq, " 不符，已标记 stale")
		return false

	var result := _agent_apply_action(String(d.get("action", "")), t, p, d, now)
	d["status"] = "done" if bool(result.get("ok", false)) else "error"
	d["result"] = result
	_agent_write_json(_agent_action_path, JSON.stringify(d))
	if bool(result.get("ok", false)):
		# 这一手之后发生的事，才是下次该念给我听的部分
		_agent_turn_mark = _agent_events.size()
	return true


func _agent_apply_action(action: String, t: int, p, d: Dictionary, now: int) -> Dictionary:
	match action:
		"pickup":
			if bool(p.get("is_holding_shotgun")):
				return {"ok": false, "error": "已经拿着枪了"}
			_send_pickup_shotgun(t, p)
			_pickup_wait_since = now
			print("[DRV] ", _role(t).get("label"), "(s", t, ") 拾枪")
			_note("%s 拾枪瞄准" % _role(t).get("label"))
			_action_gate = now + maxi(_pace_ms("pickup"), 1700 if bool(p.get("is_active")) else 0)
			_agent_turn_key = ""
			return {"ok": true, "note": "已拾枪，稍后可以 shoot"}

		"shoot":
			if not bool(p.get("is_holding_shotgun")):
				return {"ok": false, "error": "还没拾枪，请先 pickup"}
			var target := int(d.get("target", t))
			var tp = _seat_by_socket(target)
			if not is_instance_valid(tp) or int(tp.health_current) <= 0:
				return {"ok": false, "error": "目标 %d 不在桌上或已倒下" % target}
			_send_shoot_user(t, p, target)
			_shot_kind = "shot"
			_shot_socket = t
			_shot_target = target
			_shot_at = now
			_eject_pending_socket = t
			_eject_pending_kind = "shot"
			_eject_pending_at = now
			_eject_pending_seq = _agent_seq
			var b := _belief_of(t)
			print(
				"[DRV] ", _role(t).get("label"), "(s", t, ") 开枪 -> ",
				"自己" if target == t else "%s(s%d)" % [_role(target).get("label"), target],
				"  [视角 ", b["live"], "实/", b["blank"], "空]"
			)
			_note("%s 开枪 → %s" % [
				_role(t).get("label"),
				"自己" if target == t else _role(target).get("label"),
			])
			_action_gate = now + _pace_ms("action")
			_agent_turn_key = ""
			return {"ok": true, "note": "已开枪"}

		"use":
			if bool(p.get("is_holding_shotgun")):
				return {"ok": false, "error": "已经持枪，不能再使用道具，请直接 shoot"}
			var item_name := String(d.get("item", ""))
			var item_id := _agent_item_id(item_name)
			if item_id <= 0:
				return {"ok": false, "error": "未知道具：%s" % item_name}
			if _count(p, item_id) <= 0:
				return {"ok": false, "error": "背包里没有 %s" % item_name}
			return _agent_use_item(t, p, item_id, d, now)

		"pass":
			_action_gate = now + 1500
			# 强制刷新 seq，确保下一次 wait 能立刻重新拿到观察，不会因 seq 未变而死锁
			_agent_turn_key = ""
			return {"ok": true, "note": "pass：这一手不动"}

		"plan":
			var steps = d.get("steps", [])
			if not (steps is Array) or steps.is_empty():
				return {"ok": false, "error": "plan 至少要一步"}
			var clean := []
			for step in steps:
				if step is Dictionary and String(step.get("action", "")) != "":
					clean.append(step)
			if clean.is_empty():
				return {"ok": false, "error": "plan 里没有合法步骤"}
			_agent_plan.clear()
			for step in clean:
				_agent_plan.append(step)
			print("[DRV] agent 收到动作组合：", _agent_plan)
			return {"ok": true, "note": "计划已接收，Bot 会按动画节奏依次执行 %d 步" % _agent_plan.size()}

		_:
			return {"ok": false, "error": "未知动作：%s（可用 pickup / shoot / use / pass / plan）" % action}


## 执行动作组合里的一步；失败就中断整个计划，避免瞎打。
func _agent_run_plan_step(t: int, p, now: int) -> void:
	var step: Dictionary = _agent_plan[0]
	_agent_plan.remove_at(0)
	var action := String(step.get("action", ""))
	# 已经拿着枪了，pickup 这一步直接跳过，不必中断整个计划
	if action == "pickup" and bool(p.get("is_holding_shotgun")):
		print("[DRV] agent 计划里的 pickup 已满足，跳过")
		return
	# 计划里要开枪但手上还没枪：自动补一步拾枪，把这一枪排回队首
	if action == "shoot" and not bool(p.get("is_holding_shotgun")):
		_agent_plan.push_front(step)
		_agent_plan.push_front({"action": "pickup"})
		print("[DRV] agent 计划里还没拾枪，自动补一步 pickup")
		return
	var result := _agent_apply_action(action, t, p, step, now)
	if bool(result.get("ok", false)):
		print("[DRV] agent 计划步骤完成：", step, " 剩 ", _agent_plan.size(), " 步")
		if action == "pass":
			_agent_plan.clear()
	else:
		print("[DRV] agent 计划步骤失败：", step, " -> ", result)
		_log_event("计划中断：%s（%s）" % [
			_agent_step_text(step),
			String(result.get("error", "")),
		])
		_agent_plan.clear()
		_agent_turn_key = ""
		_action_gate = now + 1200


func _agent_step_text(step: Dictionary) -> String:
	var action := String(step.get("action", ""))
	match action:
		"pickup":
			return "拾枪"
		"shoot":
			return "打 %d 号位" % int(step.get("target", -1))
		"use":
			return "使用 %s" % String(step.get("item", ""))
		"pass":
			return "结束这一手"
		_:
			return action


func _agent_use_item(t: int, p, item_id: int, d: Dictionary, now: int) -> Dictionary:
	var label := _item_name(item_id)
	if item_id == ITEM_HANDSAW:
		if bool(game_state.get("MAIN_barrel_sawed_off")):
			return {"ok": false, "error": "枪管已经锯过了，不能重复使用手锯"}
		if not _use_item(t, item_id, label):
			return {"ok": false, "error": "手锯使用失败"}
	elif item_id == ITEM_REMOTE:
		# 原版 3/4 人桌进入 2 人残局时仍允许空按遥控器以腾出背包槽位，与满血香烟/剩<=2发电话保持一致
		if not _use_item(t, item_id, label):
			return {"ok": false, "error": "遥控器使用失败"}
		_remote_used_this_shot = true
	elif item_id == ITEM_MAGNIFIER:
		var before := _count(p, ITEM_MAGNIFIER)
		if not _use_item(t, item_id, label):
			return {"ok": false, "error": "放大镜使用失败"}
		_pending_info = {
			"seat": t, "kind": "magnifier", "before": before, "steal": false,
			"deadline": now + 8000,
		}
	elif item_id == ITEM_PHONE:
		var before := _count(p, ITEM_PHONE)
		if not _use_item(t, item_id, label):
			return {"ok": false, "error": "电话使用失败"}
		_phone_used_this_shot = true
		_pending_info = {
			"seat": t, "kind": "phone", "before": before, "steal": false,
			"deadline": now + 8000,
		}
	elif item_id == ITEM_JAMMER:
		if not game_state.CheckIfJammerHasEligibleTargets(p):
			return {"ok": false, "error": "没有可干扰的目标"}
		var target := int(d.get("target", -1))
		if target < 0:
			target = _pick_jam_target(t, int(_focus_by_seat.get(t, -1)))
		if target == t:
			return {"ok": false, "error": "不能对自己使用干扰器"}
		var tp = _seat_by_socket(target)
		if target < 0 or not is_instance_valid(tp) or int(tp.health_current) <= 0 or bool(tp.get("is_jammed")):
			return {"ok": false, "error": "没有可干扰的目标"}
		if not _use_item(t, item_id, "%s -> 目标%d" % [label, target]):
			return {"ok": false, "error": "干扰器使用失败"}
		# 第二步（点目标）等动画播完再发，和内置策略同一套节奏
		_queue_secondary(t, ITEM_JAMMER, target, 0, 0, _pace_ms("secondary"))
	elif item_id == ITEM_ADRENALINE:
		var want_socket := int(d.get("target", -1))
		if want_socket == t:
			return {"ok": false, "error": "不能用肾上腺素偷自己的道具"}
		var steal := _agent_pick_adrenaline_target(t, p, d)
		if steal.is_empty():
			if want_socket >= 0:
				return {"ok": false, "error": "s%d 号位没有合法可偷的道具" % want_socket}
			return {"ok": false, "error": "没有可偷的目标道具"}
		if not _use_item(
			t, item_id,
			"%s -> 偷 %d 号的%s" % [label, int(steal["socket"]), _item_name(int(steal["item_id"]))]
		):
			return {"ok": false, "error": "肾上腺素使用失败"}
		_queue_secondary(
			t, ITEM_ADRENALINE, int(steal["socket"]), int(steal["grid"]),
			int(steal["item_id"]), _pace_ms("secondary")
		)
	else:
		if not _use_item(t, item_id, label):
			return {"ok": false, "error": "%s 使用失败" % label}

	_action_gate = now + _pace_ms("action")
	_agent_turn_key = ""
	return {"ok": true, "note": "使用了 %s" % label}


func _agent_pick_adrenaline_target(t: int, p, d: Dictionary) -> Dictionary:
	var invalid = game_state.GetPropertyInvalidItems(p)
	var want_socket := int(d.get("target", -1))
	var want_item_id := _agent_item_id(String(d.get("steal_item", ""))) if d.has("steal_item") else -1
	if want_socket == t:
		return {}
	if want_socket >= 0:
		var main_inv = game_state.get("MAIN_inventory_by_socket")
		var best := {}
		var best_score := -1.0
		var fallback := {}
		var alive_count := _alive_sockets().size()
		var plive := _p_live_for(t)
		var actual0 := _actual_at0(t)
		var hp := int(p.health_current)
		var max_hp := _max_hp_of(p)
		var cur_shells := _current_shells_left()
		var wq = _seat_by_socket(want_socket)
		if main_inv is Array and want_socket >= 0 and want_socket < main_inv.size() and main_inv[want_socket] is Array:
			var slots: Array = main_inv[want_socket]
			for i in range(slots.size()):
				if is_instance_valid(wq) and not _slot_occupied(wq, i):
					continue
				var slot = slots[i]
				if not (slot is Dictionary) or slot.is_empty() or not is_instance_valid(slot.get("item_instance")):
					continue
				var iid := int(slot.get("item_id", -1))
				if iid <= 0 or iid == ITEM_ADRENALINE:
					continue
				if invalid is Array and iid < invalid.size() and bool(invalid[iid]):
					continue
				if want_item_id > 0 and iid != want_item_id:
					continue
				if fallback.is_empty():
					fallback = {"socket": want_socket, "grid": i, "item_id": iid, "score": 0.1}
				var sc := _steal_item_score(iid, p, plive, actual0, hp, max_hp, cur_shells, alive_count)
				if sc > 0.0 and sc > best_score:
					best_score = sc
					best = {"socket": want_socket, "grid": i, "item_id": iid, "score": sc}
		# 指定了目标座位但该座位无合法可偷道具时，直接返回空报错，绝不私自改偷别人
		return best if not best.is_empty() else fallback
	var steal := _pick_steal_target(
		t, p, int(_focus_by_seat.get(t, -1)), invalid, _p_live_for(t),
		_actual_at0(t), int(p.health_current), _max_hp_of(p), _current_shells_left()
	)
	if steal.is_empty():
		steal = _pick_any_valid_steal(t, p)
	return steal


## 对手回合、以及自己回合的等待期，都让观察跟着局面与剩余等待时间走，
## 否则外部看到的永远是上一手开始时的旧牌桌，容易拿旧观察下指令。
func _agent_watch_tick(now: int) -> void:
	# 结束票已经发过了，别再拿结算后的空状态覆盖它
	if _agent_game_over_sent:
		return
	if not _agent_enabled or _agent_seat < 0:
		return
	var p = _seat_by_socket(_agent_seat)
	if not is_instance_valid(p):
		return
	var shells_left := 0
	var seq_dict = game_state.get("MAIN_active_sequence_dict")
	if seq_dict is Dictionary:
		var sq = seq_dict.get("sequence_in_shotgun")
		if sq is Array:
			shells_left = sq.size()
	var cur := int(game_state.get("MAIN_active_current_turn_socket"))
	if cur != _agent_seat:
		var key := "watch|%d|%d|%d|%d|%d" % [
			int(game_state.get("MAIN_active_round_index")),
			shells_left,
			int(p.health_current),
			1 if bool(p.get("is_holding_shotgun")) else 0,
			_inventory_used_count(p),
		]
		if key != _agent_turn_key:
			_agent_turn_key = key
			_agent_seq += 1
			_agent_state_last = ""
	_agent_publish(
		_agent_seat, p, _p_live_for(_agent_seat), _known_at(_agent_seat, 0),
		int(_focus_by_seat.get(_agent_seat, -1)), shells_left, now
	)


func _agent_publish(t: int, p, plive: float, known0: int, focus: int, shells_left: int, now: int) -> void:
	if _agent_state_path == "":
		return
	var payload := _agent_observation(t, p, plive, known0, focus, shells_left, now)
	var text := JSON.stringify(payload)
	if text == _agent_state_last:
		return
	_agent_state_last = text
	_agent_write_json(_agent_state_path, text)


## 只导出「真人玩家坐在这里同样能看到的东西」，不泄露真实弹序。
func _agent_observation(t: int, p, plive: float, known0: int, focus: int, shells_left: int, now: int) -> Dictionary:
	var b := _belief_of(t)
	var items := []
	var main_inv = game_state.get("MAIN_inventory_by_socket")
	if main_inv is Array and t >= 0 and t < main_inv.size() and main_inv[t] is Array:
		var slots: Array = main_inv[t]
		for i in range(slots.size()):
			if not _slot_occupied(p, i):
				continue
			var slot = slots[i]
			if slot is Dictionary and not slot.is_empty() and is_instance_valid(slot.get("item_instance")):
				var iid := int(slot.get("item_id", -1))
				items.append({
					"grid": i,
					"item_id": iid,
					"name": _item_name(iid),
					"key": String(AGENT_ITEM_NAMES.get(iid, "unknown")),
				})

	var opponents := []
	var steal_targets := []
	var jam_targets := []
	var invalid = game_state.GetPropertyInvalidItems(p)
	var arr = handler.get("instance_property_array")
	if arr is Array:
		for q in arr:
			if not is_instance_valid(q) or int(q.socket_number) == t:
				continue
			var qs := int(q.socket_number)
			var hp := int(q.health_current)
			# 对手桌面上明牌可见的道具（真人玩家坐在桌前同样看得到）
			var q_items := []
			var q_stealable := false
			if main_inv is Array and qs >= 0 and qs < main_inv.size() and main_inv[qs] is Array:
				var qslots: Array = main_inv[qs]
				for qi in range(qslots.size()):
					if not _slot_occupied(q, qi):
						continue
					var qslot = qslots[qi]
					if qslot is Dictionary and not qslot.is_empty() and is_instance_valid(qslot.get("item_instance")):
						var qiid := int(qslot.get("item_id", -1))
						q_items.append({
							"grid": qi,
							"item_id": qiid,
							"name": _item_name(qiid),
							"key": String(AGENT_ITEM_NAMES.get(qiid, "unknown")),
						})
						if qiid > 0 and qiid != ITEM_ADRENALINE and not (invalid is Array and qiid < invalid.size() and bool(invalid[qiid])):
							q_stealable = true
			if q_stealable:
				steal_targets.append({
					"seat": qs,
					"label": String(_role(qs).get("label", "Bot")),
					"alive": hp > 0,
					"item_list": q_items,
				})
			if hp <= 0:
				continue
			var opp := {
				"seat": qs,
				"label": String(_role(qs).get("label", "Bot")),
				"hp": hp,
				"max_hp": _max_hp_of(q),
				"items": q_items.size(),
				"item_list": q_items,
				"jammed": _will_skip_next_turn(q),
				"jam_immune": _is_jam_immune(q),
				"holding": bool(q.get("is_holding_shotgun")),
			}
			opponents.append(opp)
			if not bool(q.get("is_jammed")):
				jam_targets.append(opp)

	var table_out := []
	var tbl := _table_of(t)
	for i in range(tbl.size()):
		var row: Dictionary = tbl[i]
		var v := int(row["value"])
		table_out.append({
			"pos": i,
			"value": "live" if v == LIVE else ("blank" if v == BLANK else "unknown"),
			"source": String(row.get("src", "")),
			"flipped": int(row.get("flipped", 0)),
		})
	var known := []
	for row in table_out:
		if String(row["value"]) != "unknown":
			known.append({
				"offset": int(row["pos"]),
				"shell": String(row["value"]),
				"source": String(row["source"]),
			})

	var next_actual := _table_next_actual(t)
	# 下一发这个结论是「事实」（放大镜/电话）还是「推断」（按剩余配比推的）—— 外部据此决定敢不敢下注
	var next_src := ""
	if _known_src.has(t):
		var src_map: Dictionary = _known_src[t]
		if src_map.has(0):
			next_src = String(src_map[0])

	var actions := []
	var holding_gun := bool(p.get("is_holding_shotgun"))
	var alive_count := _alive_sockets().size()
	if holding_gun:
		for o in opponents:
			actions.append({"action": "shoot", "target": int(o["seat"])})
		actions.append({"action": "shoot", "target": t, "note": "对自己开枪"})
	else:
		actions.append({"action": "pickup"})
		var seen_use := {}
		for it in items:
			var iid := int(it["item_id"])
			if seen_use.has(iid):
				continue
			if iid == ITEM_HANDSAW and bool(game_state.get("MAIN_barrel_sawed_off")):
				continue
			if iid == ITEM_JAMMER and jam_targets.is_empty():
				continue
			if iid == ITEM_ADRENALINE and steal_targets.is_empty():
				continue
			seen_use[iid] = true
			var act := {
				"action": "use",
				"item": String(it["key"]),
				"item_id": iid,
				"name": String(it["name"]),
			}
			if iid == ITEM_JAMMER:
				act["targets"] = jam_targets.duplicate()
			elif iid == ITEM_ADRENALINE:
				act["targets"] = steal_targets.duplicate()
			elif iid == ITEM_PHONE and shells_left <= 2:
				act["note"] = "剩余不足3发，使用无信息"
			elif iid == ITEM_REMOTE and alive_count < 3:
				act["note"] = "存活不足3人，使用仅腾格"
			actions.append(act)
	actions.append({"action": "pass"})

	var feed := []
	var start := maxi(0, _hud_log.size() - 6)
	for i in range(start, _hud_log.size()):
		feed.append(String(_hud_log[i]))

	# 从上一手结束到这一手之间，全场发生了什么
	var turn_log := []
	var from_idx := clampi(_agent_turn_mark, 0, _agent_events.size())
	for i in range(from_idx, _agent_events.size()):
		turn_log.append(String(_agent_events[i]["text"]))

	var ready_ms := maxi(0, _action_gate - now)
	var blocked := ""
	var cur_turn_s := int(game_state.get("MAIN_active_current_turn_socket"))
	var has_turn := bool(p.get("has_turn"))
	var grabbing_now := bool(game_state.get("MAIN_item_grabbing_in_progress"))
	var loading_now := bool(game_state.get("MAIN_shotgun_loading_in_progress"))
	var winning_now := bool(game_state.get("MAIN_running_win_routine"))
	var fp_shoot_ready := _is_first_person_shoot_ready(p, now)
	var fp_turn_ready := _is_first_person_turn_ready(p, now)
	if not _pending_secondary.is_empty():
		blocked = "secondary"
		ready_ms = maxi(ready_ms, maxi(0, int(_pending_secondary.get("ready_at", 0)) - now) + 400)
	elif not _agent_plan.is_empty():
		blocked = "plan"
		ready_ms = maxi(ready_ms, 500)
	elif cur_turn_s == t and (not has_turn or not fp_turn_ready or not fp_shoot_ready or bool(p.get("is_viewing_jammer")) or bool(p.get("is_stealing_item"))):
		# 开枪/用道具动画（~4.7s）、PassTurn 权限落地（0.3s）或主视角举枪动画（1.55s）尚未播完前，明确标为阻塞，防止 wait 提前拿到旧快照
		blocked = "animating"
		ready_ms = maxi(ready_ms, maxi(0, _fp_turn_ready_at - now) if not fp_turn_ready else 500)

	var really_my_turn := (
		cur_turn_s == t
		and has_turn
		and int(p.health_current) > 0
		and not bool(p.get("is_grabbing_items"))
		and not grabbing_now
		and not loading_now
		and not winning_now
		and shells_left > 0
	)

	return {
		"seq": _agent_seq,
		"seat": t,
		"label": String(_role(t).get("label", "AGENT")),
		"round": int(game_state.get("MAIN_active_round_index")) + 1,
		"round_total": _hud_total_rounds(),
		"stage": _hud_stage_text(),
		"game_over": _agent_game_over(),
		"last_winner": _last_winner,
		"you_won": _last_winner == _agent_seat,
		"you_died": _agent_just_died,
		"your_turn": really_my_turn,
		"you": {
			"hp": int(p.health_current),
			"max_hp": _max_hp_of(p),
			"holding_shotgun": holding_gun,
			"jammed": _will_skip_next_turn(p),
			"jam_immune": _is_jam_immune(p),
			"items": items,
		},
		"opponents": opponents,
		"shells_left": shells_left,
		"public_shells": {"live": int(b["live"]), "blank": int(b["blank"])},
		"magazine": {
			"loaded": {"live": int(_round_loaded["live"]), "blank": int(_round_loaded["blank"])},
			"remaining": {"live": int(b["live"]), "blank": int(b["blank"])},
			"shells_left": shells_left,
		},
		"shell_table": table_out,
		"known": known,
		"next_shell": "live" if next_actual == LIVE else ("blank" if next_actual == BLANK else "unknown"),
		"next_shell_original": "live" if known0 == LIVE else ("blank" if known0 == BLANK else "unknown"),
		"next_shell_src": next_src,
		"p_live_next": snappedf(plive, 0.001),
		"sawed_off": bool(game_state.get("MAIN_barrel_sawed_off")),
		"focus": focus,
		"legal_actions": actions,
		"timeout_ms": _agent_timeout_ms,
		"ready_in_ms": ready_ms,
		"blocked_by": blocked,
		"last_result": _agent_last_result,
		"turn_log": turn_log,
		"hint": "发道具阶段由 Bot 自动完成，不用管；轮到你时按 legal_actions 下指令，也可以一次给一串（act plan）。",
		"feed": feed,
	}


## 整局是否已经打完（最后一局结算中，或场景已经离开牌桌）。
func _agent_game_over() -> bool:
	if not is_instance_valid(game_state):
		return true
	if bool(game_state.get("MAIN_running_win_routine")):
		if int(game_state.get("MAIN_active_round_index")) + 1 >= _hud_total_rounds():
			return true
	var scene := get_tree().current_scene
	if scene == null or String(scene.name) != "mp_main":
		return true
	return false


func _agent_item_id(name: String) -> int:
	var k := name.strip_edges().to_lower()
	if AGENT_ITEM_IDS.has(k):
		return int(AGENT_ITEM_IDS[k])
	if k.is_valid_int():
		return int(k)
	return -1


## 整局结束时写一份最小的「结束」观察，让外部立刻知道打完了，而不是等超时。
func _agent_emit_game_over() -> void:
	if _agent_state_path == "":
		return
	var cur := 0
	var total := 0
	if is_instance_valid(game_state):
		cur = int(game_state.get("MAIN_active_round_index")) + 1
		total = _hud_total_rounds()
	var turn_log := []
	var from_idx := clampi(_agent_turn_mark, 0, _agent_events.size())
	for i in range(from_idx, _agent_events.size()):
		turn_log.append(String(_agent_events[i]["text"]))
	_agent_seq += 1
	_agent_state_last = ""
	var payload := {
		"seq": _agent_seq,
		"game_over": true,
		"stage": "结算",
		"round": cur,
		"round_total": total,
		"last_winner": _last_winner,
		"you_won": _last_winner == _agent_seat,
		"your_turn": false,
		"you": {},
		"opponents": [],
		"last_result": _agent_last_result,
		"turn_log": turn_log,
		"legal_actions": [],
	}
	_agent_write_json(_agent_state_path, JSON.stringify(payload))
	print("[DRV] 整局结束，已写出结束标记")


func _agent_write_json(path: String, text: String) -> void:
	var tmp := path + ".tmp"
	var f := FileAccess.open(tmp, FileAccess.WRITE)
	if f == null:
		print("[DRV] 写 agent 数据失败：", tmp)
		return
	f.store_string(text)
	f.close()
	DirAccess.rename_absolute(tmp, path)


func _try_survive(t: int, p, persona: Dictionary, hp: int, max_hp: int) -> bool:
	if _count(p, ITEM_CIGARETTES) <= 0 or hp >= max_hp:
		return false
	var urgent := (hp <= 1) or (hp * 2 <= max_hp)
	var bag_full := _inventory_used_count(p) >= 6
	if urgent or bag_full or randf() > float(persona["hoard"]) * 0.75:
		return _use_item(t, ITEM_CIGARETTES, "香烟")
	return false


## 原版 MP_GameStateManager.GetBurnerPhone_VerbalIndex 仅从 0-based [2 .. min(shells_left-1, 6)] 抽检；
## 若该窗口内已全部已知（例如剩 3 发且第 3 发早已被探明），打电话信息增量为 0。
func _has_unknown_phone_target(s: int, shells_left: int) -> bool:
	if shells_left <= 2:
		return false
	var t := _table_of(s)
	var hi := mini(shells_left - 1, 6)
	for idx in range(2, hi + 1):
		if idx >= t.size() or int(t[idx]["value"]) == UNKNOWN:
			return true
	return false


func _try_scout(t: int, p, persona: Dictionary, plive: float, known0: int, shells_left: int) -> bool:
	if known0 != UNKNOWN or plive <= 0.01 or plive >= 0.99:
		return false
	var info_w := float(persona["info"])
	var hoard_w := float(persona["hoard"])

	if _count(p, ITEM_MAGNIFIER) > 0:
		var chance := clampf(0.45 + info_w * 0.30 - hoard_w * 0.15, 0.35, 0.96)
		if randf() < chance:
			var before := _count(p, ITEM_MAGNIFIER)
			if _use_item(t, ITEM_MAGNIFIER, "放大镜"):
				_pending_info = {
					"seat": t,
					"kind": "magnifier",
					"before": before,
					"steal": false,
					"deadline": _now() + 8000,
				}
				return true

	# 原版电话仅在有效抽检窗口 [2 .. min(shells_left-1, 6)] 内尚有未知弹位时才带来新信息
	if _count(p, ITEM_PHONE) > 0 and not _phone_used_this_shot and _has_unknown_phone_target(t, shells_left):
		var chance := clampf(0.35 + info_w * 0.25 - hoard_w * 0.15, 0.25, 0.90)
		if randf() < chance:
			var before := _count(p, ITEM_PHONE)
			if _use_item(t, ITEM_PHONE, "一次性电话"):
				_phone_used_this_shot = true
				_pending_info = {
					"seat": t,
					"kind": "phone",
					"before": before,
					"steal": false,
					"deadline": _now() + 8000,
				}
				return true
	return false


func _try_inverter(t: int, p, persona: Dictionary, plive: float, known0: int, shells_left: int, focus: int) -> bool:
	if _count(p, ITEM_INVERTER) <= 0 or _inverted_this_shot:
		return false
	# Pinky 谨慎策略：若自身信念弹序剩余全是空弹，哪怕手上有逆变器也不用，全部打自己以保下轮先手
	if String(_role(t).get("persona", "")) == "Pinky" and _believes_all_remaining_blank(t, shells_left):
		return false
	var sure_blank := (known0 == BLANK) or (plive <= 0.001)
	var has_saw := _count(p, ITEM_HANDSAW) > 0 or bool(game_state.get("MAIN_barrel_sawed_off"))
	var fp = _seat_by_socket(focus) if focus >= 0 else null
	var target_low := is_instance_valid(fp) and int(fp.health_current) <= (2 if has_saw else 1)
	if sure_blank:
		# 最后一发空包 / 可配合斩杀 / 进攻型性格主动化空为实
		if shells_left == 1 or target_low or (has_saw and randf() < 0.75) or randf() < clampf(float(persona["aggr"]) * 0.30, 0.15, 0.65):
			return _use_item(t, ITEM_INVERTER, "逆变器（空包转实弹）")
		return false
	# 未知但大概率空包（<= 0.30，参考 MoreRollers）且无放大镜时，进攻型或持手锯可反转为高概率实弹
	if known0 == UNKNOWN and plive <= 0.30 and shells_left >= 2 and _count(p, ITEM_MAGNIFIER) == 0:
		if (has_saw and randf() < 0.55) or randf() < clampf(float(persona["aggr"]) * 0.25, 0.12, 0.55):
			return _use_item(t, ITEM_INVERTER, "逆变器（低实弹率反转）")
	return false


func _try_beer(t: int, p, persona: Dictionary, plive: float, known0: int, shells_left: int) -> bool:
	if _count(p, ITEM_BEER) <= 0:
		return false
	# 枪管已锯短时绝不喝啤酒退弹浪费双倍伤害
	if bool(game_state.get("MAIN_barrel_sawed_off")):
		return false
	# 确定当前是实弹或空包时，直接打人/打自己比喝啤酒更赚
	if known0 != UNKNOWN or plive <= 0.01 or plive >= 0.99:
		return false
	# 剩 1 发且不确定时不必喝（不喝也是 50/50 决策，保留给下一轮更灵活）
	if shells_left <= 1:
		return false
	# 处于最难猜的区间且手里没放大镜时，喝啤酒排雷并获公开信息
	if _count(p, ITEM_MAGNIFIER) == 0 and plive >= 0.32 and plive <= 0.72:
		var chance := clampf(0.45 + float(persona["info"]) * 0.15 - float(persona["hoard"]) * 0.20, 0.25, 0.80)
		if randf() < chance:
			return _use_item(t, ITEM_BEER, "啤酒（退弹控风险）")
	return false


## 评估当前使用遥控器反转回合顺序是否能让「本 Bot 认定的对手」更晚轮到行动。
## 例：4 人局顺序 A-B-C-D，A 认为 B 有威胁（下家，步数 1），反转成 A-D-C-B 后 B 变步数 3 -> 有利；
## 若对手是对桌 C（步数 2，反转后仍为 2）或上家 D（步数 3 -> 1），则没必要调转，先攒着。
func _remote_is_beneficial(t: int, focus: int = -1) -> bool:
	var alive := _alive_sockets()
	if alive.size() < 3:
		return false
	var idx_t := alive.find(t)
	if idx_t < 0:
		return false
	var target := focus
	if target < 0 or target == t or not alive.has(target):
		target = int(_focus_by_seat.get(t, -1))
	if target < 0 or target == t or not alive.has(target):
		target = _choose_focus(t)
	if target < 0 or target == t or not alive.has(target):
		return false
	var p_target = _seat_by_socket(target)
	# 目标下一回合已被干扰器跳过，无需再浪费遥控器推迟
	if _will_skip_next_turn(p_target):
		return false
	var n := alive.size()
	var idx_target := alive.find(target)
	var order := String(game_state.get("MAIN_active_turn_order"))
	var steps_cur := (idx_target - idx_t + n) % n if order == "CW" else (idx_t - idx_target + n) % n
	var steps_rev := n - steps_cur
	return steps_rev > steps_cur


func _try_disrupt(t: int, p, persona: Dictionary, plive: float, known0: int, hp: int, max_hp: int, shells_left: int, focus: int) -> bool:
	var patience_w := float(persona["patience"])

	# 5a. 干扰器：严格检查 is_jammed 与合法目标
	if _count(p, ITEM_JAMMER) > 0 and game_state.CheckIfJammerHasEligibleTargets(p):
		var jam_target := _pick_jam_target(t, focus)
		if jam_target >= 0:
			var bag_pressure := _inventory_used_count(p) >= 6
			var use_prob := 0.90 if (bag_pressure or plive >= 0.5 or known0 == LIVE) else clampf(0.75 - patience_w * 0.35, 0.30, 0.85)
			if randf() < use_prob:
				if _use_item(t, ITEM_JAMMER, "干扰器 -> 目标%d" % jam_target):
					_queue_secondary(t, ITEM_JAMMER, jam_target, 0, 0, _pace_ms("secondary"))
					return true

	# 5b. 遥控器：仅 3 人及以上存活且能让目标对手更晚行动时主动使用（对桌/已靠后则先攒着；若本枪已稳杀该目标也不浪费）
	if _count(p, ITEM_REMOTE) > 0 and not _remote_used_this_shot and _remote_is_beneficial(t, focus):
		var fp = _seat_by_socket(focus) if focus >= 0 else null
		var has_saw := bool(game_state.get("MAIN_barrel_sawed_off")) or _count(p, ITEM_HANDSAW) > 0
		var sure_kill_focus := (known0 == LIVE or plive >= 0.999) and is_instance_valid(fp) and int(fp.health_current) <= (2 if has_saw else 1)
		if not sure_kill_focus:
			var target_label := String(_role(focus).get("label", "对手")) if focus >= 0 else "对手"
			if _use_item(t, ITEM_REMOTE, "遥控器（反转顺序，延后%s）" % target_label):
				_remote_used_this_shot = true
				return true

	# 5c. 肾上腺素：独立门卫，走原版合法校验与二次偷窃协议
	if _count(p, ITEM_ADRENALINE) > 0:
		var invalid = game_state.GetPropertyInvalidItems(p)
		# 同时用 _has_any_valid_steal 兜底，规避原版 GetPropertyInvalidItems 在「肾上腺素+失效手锯/干扰器」混合时的漏判
		if invalid is Array and ITEM_ADRENALINE < invalid.size() and not bool(invalid[ITEM_ADRENALINE]) and _has_any_valid_steal(t, p):
			var steal := _pick_steal_target(t, p, focus, invalid, plive, known0, hp, max_hp, shells_left)
			if not steal.is_empty():
				var min_score := 0.65 + patience_w * 0.20
				var steal_score := float(steal["score"])
				# 满包清仓可适度降低门槛，但绝不强偷无用或负收益道具（要求正收益 >= 0.50）
				if steal_score >= min_score or (_inventory_used_count(p) >= 6 and steal_score >= 0.50):
					var target_s := int(steal["socket"])
					var target_g := int(steal["grid"])
					var target_iid := int(steal["item_id"])
					if _use_item(t, ITEM_ADRENALINE, "肾上腺素 -> 偷 %d 号的%s" % [target_s, _item_name(target_iid)]):
						_queue_secondary(t, ITEM_ADRENALINE, target_s, target_g, target_iid, _pace_ms("secondary"))
						return true

	return false


func _try_handsaw(t: int, p, persona: Dictionary, plive: float, known0: int, focus: int) -> bool:
	if _count(p, ITEM_HANDSAW) <= 0 or bool(game_state.get("MAIN_barrel_sawed_off")):
		return false
	var fp = _seat_by_socket(focus) if focus >= 0 else null
	var target_hp := int(fp.health_current) if is_instance_valid(fp) else 2
	# 锁定目标仅剩 1 血时锯枪纯属溢出浪费（与 MoreRollers 一致）
	if target_hp <= 1:
		return false
	var sure_live := (known0 == LIVE) or (plive >= 0.999)
	if sure_live:
		return _use_item(t, ITEM_HANDSAW, "手锯（确信实弹）")
	# 高攻击性格在大概率实弹时敢搏一手
	if float(persona["aggr"]) >= 1.5 and plive >= 0.72 and target_hp >= 2 and randf() < 0.65:
		return _use_item(t, ITEM_HANDSAW, "手锯（强押实弹）")
	return false


func _send_pickup_shotgun(t: int, p) -> void:
	# 主视角（is_active）走原版客户端 PickupShotgun()，自动关闭桌面主权限与光标
	if is_instance_valid(p) and bool(p.get("is_active")):
		var sg = p.get("shotgun")
		if is_instance_valid(sg) and sg.has_method("PickupShotgun"):
			sg.PickupShotgun()
			return
	packets.PipeData({
		"packet category": "MP_PacketVerification",
		"packet alias": "pickup shotgun request",
		"sent_from": "client",
		"packet_id": 10,
		"sent_from_socket": t,
	})


func _send_shoot_user(t: int, p, target: int) -> void:
	# 主视角（is_active）走原版客户端 Shoot(null, target)，关闭 ui_you / hover_pan / checking / 手柄提示
	if is_instance_valid(p) and bool(p.get("is_active")):
		var sg = p.get("shotgun")
		if is_instance_valid(sg) and sg.has_method("Shoot"):
			sg.Shoot(null, target)
			return
	packets.PipeData({
		"packet category": "MP_PacketVerification",
		"packet alias": "shoot user request",
		"sent_from": "client",
		"packet_id": 12,
		"sent_from_socket": t,
		"socket_to_shoot": target,
	})


func _strike(t: int, p, persona: Dictionary, plive: float, actual0: int, focus: int) -> void:
	var now := _now()
	var sawed_off := bool(game_state.get("MAIN_barrel_sawed_off"))
	var hp := int(p.health_current)
	var dmg := 2 if sawed_off else 1
	var shoot_self := false
	if actual0 == BLANK or plive <= 0.001:
		shoot_self = true
	elif actual0 == LIVE or plive >= 0.999:
		shoot_self = false
	elif sawed_off:
		# 枪管已锯短且当前弹不确定（非确认空包）：严禁拿 2 倍伤害猎枪朝自己开火（同时屏蔽 noise 抖动）
		shoot_self = false
	else:
		var thresh := clampf(0.32 + float(persona["risk"]) * 0.14 - float(persona["aggr"]) * 0.06, 0.12, 0.62)
		# 残血防呆（参考 MoreRollers）：中弹即死时仅在极低实弹率（< 0.20）才敢赌空包打自己
		if hp <= dmg:
			thresh = minf(thresh, 0.20)
		shoot_self = plive < thresh
		if randf() < float(persona["noise"]) and absf(plive - 0.5) < 0.28:
			if not (not shoot_self and hp <= dmg):
				shoot_self = not shoot_self

	if not bool(p.get("is_holding_shotgun")):
		_send_pickup_shotgun(t, p)
		_pickup_wait_since = now
		print("[DRV] ", _role(t).get("label"), "(s", t, ") 拾枪")
		_note("%s 拾枪瞄准" % _role(t).get("label"))
		# 第一人称拾枪动画约 1.55s，留足间隔避免动画未完提前开枪
		_action_gate = now + maxi(_pace_ms("pickup"), 1700 if bool(p.get("is_active")) else 0)
		return

	# 主视角拾枪后需等 PickupShotgun_FirstPerson 1.55s 协程跑完再开枪，防反写镜头
	if not _is_first_person_shoot_ready(p, now):
		return

	var target := t
	if not shoot_self:
		var fp = _seat_by_socket(focus) if focus >= 0 else null
		if is_instance_valid(fp) and int(fp.health_current) > 0 and focus != t:
			target = focus
		else:
			target = _pick_target(t, persona)

	_send_shoot_user(t, p, target)
	_shot_kind = "shot"
	_shot_socket = t
	_shot_target = target
	_shot_at = now
	_eject_pending_socket = t
	_eject_pending_kind = "shot"
	_eject_pending_at = now
	_eject_pending_seq = _agent_seq if t == _agent_seat else 0
	var b := _belief_of(t)
	var who := "自己" if target == t else "%s(s%d)" % [_role(target).get("label"), target]
	print(
		"[DRV] ", _role(t).get("label"), "(s", t, ") 开枪 -> ", who,
		"  [视角 ", b["live"], "实/", b["blank"], "空 P=", snappedf(plive, 0.01), "]"
	)
	_note("%s 开枪 → %s  (P实=%s)" % [
		_role(t).get("label"),
		"自己" if target == t else _role(target).get("label"),
		snappedf(plive, 0.01),
	])
	_action_gate = now + _pace_ms("action")


# ---------------------------------------------------------------- 目标与威胁
func _update_focus(t: int, now: int, log_change: bool = true) -> int:
	var prev := int(_focus_by_seat.get(t, -1))
	if prev >= 0 and prev != t:
		var cp = _seat_by_socket(prev)
		if is_instance_valid(cp) and int(cp.health_current) > 0 and now - int(_focus_tick.get(t, 0)) < 12000:
			return prev
	var picked := _choose_focus(t)
	_focus_by_seat[t] = picked
	_focus_tick[t] = now
	# 12 秒到期后重选到同一目标时不要重复记事件，否则 feed / 流水里会出现连串相同的「锁定目标」
	if log_change and picked >= 0 and picked != prev:
		print("[DRV] ", _role(t).get("label"), "(s", t, ") 锁定目标 -> ", _role(picked).get("label"), "(s", picked, ") 威胁=", snappedf(_threat_of(t, picked), 0.01))
		_note("%s 锁定目标 → %s" % [_role(t).get("label"), _role(picked).get("label")])
	return picked


func _choose_focus(t: int) -> int:
	var persona := _persona(t)
	var best := -1
	var best_score := -1.0e9
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return -1
	for q in arr:
		if not is_instance_valid(q) or int(q.socket_number) == t or int(q.health_current) <= 0:
			continue
		var s := int(q.socket_number)
		var score := 0.0
		match String(persona["pick"]):
			"weakest":
				score = -float(q.health_current) * 2.0 + float(_inventory_used_count(q)) * 0.1
			"strongest":
				score = float(q.health_current) * 2.0 + float(_inventory_used_count(q)) * 0.35
			"threat":
				score = _threat_of(t, s)
			_:
				score = randf()
		if score > best_score:
			best_score = score
			best = s
	return best


func _threat_of(observer: int, s: int) -> float:
	var p = _seat_by_socket(s)
	if not is_instance_valid(p) or int(p.health_current) <= 0:
		return -1.0
	var hp_ratio := float(p.health_current) / float(maxi(1, _max_hp_of(p)))
	var items := float(_inventory_used_count(p))
	var next_bonus := 0.0
	var order := String(game_state.get("MAIN_active_turn_order"))
	var nxt := _next_alive_socket(observer, order)
	if s == nxt and not _will_skip_next_turn(p):
		next_bonus = 1.0
	var grudge := 0.0
	if _hurt_by.has(observer):
		var m: Dictionary = _hurt_by[observer]
		grudge = float(m.get(s, 0))
	return 0.38 * hp_ratio + 0.27 * minf(items, 5.0) / 5.0 + 0.20 * next_bonus + 0.15 * minf(grudge, 4.0) / 4.0


func _pick_jam_target(t: int, focus: int) -> int:
	# 优先干扰主目标；若不可干扰，挑威胁最高的未干扰存活对手
	if focus >= 0 and focus != t:
		var fp = _seat_by_socket(focus)
		if is_instance_valid(fp) and int(fp.health_current) > 0 and not bool(fp.get("is_jammed")):
			return focus
	var best := -1
	var best_score := -1.0e9
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return -1
	for q in arr:
		if not is_instance_valid(q) or int(q.socket_number) == t:
			continue
		if int(q.health_current) <= 0 or bool(q.get("is_jammed")):
			continue
		var s := int(q.socket_number)
		var sc := _threat_of(t, s)
		if sc > best_score:
			best_score = sc
			best = s
	return best


# ---------------------------------------------------------------- 两步道具（干扰器 / 肾上腺素）
func _cleanup_first_person_jammer_ui(p) -> void:
	if not is_instance_valid(p):
		return
	p.set("is_on_jammer_selection", false)
	var jm = p.get("jammer_manager")
	if is_instance_valid(jm):
		var cols = jm.get("button_colliders")
		if cols is Array:
			for c in cols:
				if is_instance_valid(c):
					c.set("disabled", true)
		var brs = jm.get("button_intbranches")
		if brs is Array:
			for b in brs:
				if is_instance_valid(b):
					b.set("interactionAllowed", false)
		if jm.has_method("SetJammerControllerPrompts"):
			jm.SetJammerControllerPrompts(false)
	var perms = p.get("permissions")
	if is_instance_valid(perms) and perms.has_method("SetMainPermission"):
		perms.SetMainPermission(false)


## 对齐原版 MP_UserInstanceProperties.ReceivePacket_TimeoutExceeded 的完整两步道具软复位，
## 避免仅改布尔标志却遗留镜头、低通滤波、手柄提示、干扰器循环音或权限倒置。
func _reset_secondary_state(p, item_id: int = 0) -> void:
	if not is_instance_valid(p):
		return
	var was_jammer := (item_id == ITEM_JAMMER) or bool(p.get("is_viewing_jammer"))
	var was_steal := (item_id == ITEM_ADRENALINE) or bool(p.get("is_stealing_item"))
	var is_act := bool(p.get("is_active"))
	if was_jammer:
		_cleanup_first_person_jammer_ui(p)
		var ii = p.get("item_interaction")
		if is_instance_valid(ii) and ii.has_method("ReturnJammerAfterTimeout"):
			ii.ReturnJammerAfterTimeout()
		p.set("is_viewing_jammer", false)
	if was_steal:
		p.set("is_stealing_item", false)
		if is_act:
			var cam = p.get("cam")
			if is_instance_valid(cam) and cam.has_method("BeginLerp"):
				cam.BeginLerp("home")
			var flt = inter.get("filter") if is_instance_valid(inter) else null
			if is_instance_valid(flt) and flt.has_method("PanLowPass_In"):
				flt.PanLowPass_In()
			if p.has_method("SetAdrenalineControllerPrompts"):
				p.SetAdrenalineControllerPrompts(false)
	p.set("is_on_secondary_interaction", false)
	p.set("is_interacting_with_item", false)
	if is_act and (was_jammer or was_steal):
		var perms = p.get("permissions")
		if is_instance_valid(perms) and perms.has_method("SetMainPermission"):
			perms.SetMainPermission(true)
		if p.has_method("SetTurnControllerPrompts"):
			p.SetTurnControllerPrompts(true)


func _queue_secondary(s: int, item_id: int, target_socket: int, grid: int, target_item_id: int, delay_ms: int) -> void:
	var now := _now()
	# 原版第三人称肾上腺素协程不提前 return，必定在 ~2.37s 处调用 EndItemInteraction 强行写回 has_turn=true；
	# 若在 1.20s~2.37s 间发偷窃包，会导致被偷道具播放中途被强行解锁回合甚至双重开火。强制 >= 2600ms 规避该竞态。
	if item_id == ITEM_ADRENALINE:
		var sp = _seat_by_socket(s)
		if is_instance_valid(sp) and not bool(sp.get("is_active")):
			delay_ms = maxi(delay_ms, 2600)
	_pending_secondary = {
		"seat": s,
		"item_id": item_id,
		"target": target_socket,
		"grid": grid,
		"target_item_id": target_item_id,
		"ready_at": now + delay_ms,
		"deadline": now + 11000,
	}


func _drive_secondary() -> void:
	var now := _now()

	# 兜底自愈：若当前回合 Bot 处于两步道具等待状态但 _pending_secondary 为空，自动补排防止永久卡死
	if _pending_secondary.is_empty():
		var cur_t := int(game_state.get("MAIN_active_current_turn_socket"))
		if _active_seats.has(cur_t) and String(_role(cur_t).get("role")) != "human":
			var cp = _seat_by_socket(cur_t)
			if is_instance_valid(cp) and bool(cp.get("has_turn")):
				if bool(cp.get("is_viewing_jammer")):
					var jt := _pick_jam_target(cur_t, int(_focus_by_seat.get(cur_t, -1)))
					if jt >= 0:
						_queue_secondary(cur_t, ITEM_JAMMER, jt, 0, 0, 900)
					else:
						_reset_secondary_state(cp, ITEM_JAMMER)
				elif bool(cp.get("is_stealing_item")):
					var fallback := _pick_any_valid_steal(cur_t, cp)
					if not fallback.is_empty():
						_queue_secondary(cur_t, ITEM_ADRENALINE, int(fallback["socket"]), int(fallback["grid"]), int(fallback["item_id"]), 900)
					else:
						_reset_secondary_state(cp, ITEM_ADRENALINE)
		return

	if now > int(_pending_secondary.get("deadline", 0)):
		print("[DRV] 二次交互超时，清理状态防卡死：", _pending_secondary)
		var timed_s := int(_pending_secondary.get("seat", -1))
		var timed_p = _seat_by_socket(timed_s)
		if is_instance_valid(timed_p):
			_reset_secondary_state(timed_p, int(_pending_secondary.get("item_id", 0)))
		_pending_secondary.clear()
		return
	if now < int(_pending_secondary.get("ready_at", 0)):
		return

	var s := int(_pending_secondary.get("seat", -1))
	var p = _seat_by_socket(s)
	if not is_instance_valid(p):
		_pending_secondary.clear()
		return

	var item_id := int(_pending_secondary.get("item_id", 0))
	var deadline := int(_pending_secondary.get("deadline", 0))
	var is_act := bool(p.get("is_active"))
	if item_id == ITEM_JAMMER:
		if not bool(p.get("is_viewing_jammer")):
			return
		# 主视角 BootupJammer() 约 2.5s 后才置 is_on_jammer_selection=true，等它播完再确认防 UI 反向弹出
		if is_act and not bool(p.get("is_on_jammer_selection")) and now < deadline - 2500:
			return
		var target_s := int(_pending_secondary.get("target", -1))
		var tp = _seat_by_socket(target_s)
		if not is_instance_valid(tp) or int(tp.health_current) <= 0 or bool(tp.get("is_jammed")):
			target_s = _pick_jam_target(s, -1)
		if target_s < 0:
			_reset_secondary_state(p, ITEM_JAMMER)
			_pending_secondary.clear()
			return
		if is_act:
			_cleanup_first_person_jammer_ui(p)
		packets.PipeData({
			"packet category": "MP_PacketVerification",
			"packet alias": "secondary item interaction request",
			"sent_from": "client",
			"packet_id": 24,
			"sent_from_socket": s,
			"item_id": ITEM_JAMMER,
			"has_exit_animation": true,
			"item_selected_socket_number": target_s,
			"item_selected_local_grid_index": 0,
		})
		print("[DRV] ", _role(s).get("label"), "(s", s, ") 干扰器锁定 -> ", _role(target_s).get("label"), "(s", target_s, ")")
		_note("%s 干扰 → %s 跳过回合" % [_role(s).get("label"), _role(target_s).get("label")])
		_pending_secondary.clear()
		_action_gate = now + _pace_ms("action")
		return

	if item_id == ITEM_ADRENALINE:
		if not bool(p.get("is_stealing_item")):
			return
		# 主视角 BeginItemStealing() 约 3.12s 后打开 bp_adrenaline，等它跑完再偷防协程醒来反写镜头和提示
		if is_act and now < deadline - 2500:
			var bpa = p.get("bp_adrenaline")
			if is_instance_valid(bpa) and not bool(bpa.get("visible")):
				return
		var target_s := int(_pending_secondary.get("target", -1))
		var target_g := int(_pending_secondary.get("grid", -1))
		var target_iid := int(_pending_secondary.get("target_item_id", 0))

		# 直接核对原版权威背包 MAIN_inventory_by_socket，确保道具实例存在
		var valid_slot := _is_valid_main_slot(target_s, target_g, target_iid)
		if not valid_slot:
			var invalid = game_state.GetPropertyInvalidItems(p)
			var retry := _pick_steal_target(s, p, int(_focus_by_seat.get(s, -1)), invalid, _p_live_for(s), _actual_at0(s), int(p.health_current), _max_hp_of(p), _current_shells_left())
			if retry.is_empty():
				retry = _pick_any_valid_steal(s, p)
			if retry.is_empty():
				_reset_secondary_state(p, ITEM_ADRENALINE)
				_pending_secondary.clear()
				return
			target_s = int(retry["socket"])
			target_g = int(retry["grid"])
			target_iid = int(retry["item_id"])

		# 原版肾上腺素偷窃协议：发 packet_id=22 + stealing_item=true
		packets.PipeData({
			"packet category": "MP_PacketVerification",
			"packet alias": "interact with item request",
			"sent_from": "client",
			"packet_id": 22,
			"item_socket_number": target_s,
			"local_grid_index": target_g,
			"item_id": target_iid,
			"stealing_item": true,
			"sent_from_socket": s,
		})
		print("[DRV] ", _role(s).get("label"), "(s", s, ") 偷取并发动 -> ", _role(target_s).get("label"), " 的 ", _item_name(target_iid))
		_note("%s 肾上腺素偷走 %s 的%s" % [_role(s).get("label"), _role(target_s).get("label"), _item_name(target_iid)])
		if target_iid == ITEM_BEER:
			# 偷来的啤酒会被游戏立刻喝掉：先挂上待确认动作，
			# 退弹时才能记成「喝啤酒，退掉一发…」而不是「打出」。
			_shot_kind = "beer"
			_shot_socket = s
			_shot_at = now
			_eject_pending_socket = s
			_eject_pending_kind = "beer"
			_eject_pending_at = now
			_eject_pending_seq = _agent_seq if s == _agent_seat else 0

		# 衔接偷来道具产生的私密信息或二次交互
		_pending_secondary.clear()
		if target_iid == ITEM_MAGNIFIER:
			_pending_info = {
				"seat": s,
				"kind": "magnifier",
				"before": 0,
				"steal": true,
				"target_seat": target_s,
				"target_grid": target_g,
				"deadline": now + 6000,
			}
		elif target_iid == ITEM_PHONE:
			_phone_used_this_shot = true
			_pending_info = {
				"seat": s,
				"kind": "phone",
				"before": 0,
				"steal": true,
				"target_seat": target_s,
				"target_grid": target_g,
				"deadline": now + 6000,
			}
		elif target_iid == ITEM_REMOTE:
			_remote_used_this_shot = true
		elif target_iid == ITEM_JAMMER:
			var jam_target := _pick_jam_target(s, int(_focus_by_seat.get(s, -1)))
			if jam_target >= 0:
				_queue_secondary(s, ITEM_JAMMER, jam_target, 0, 0, _pace_ms("secondary"))
		_action_gate = now + _pace_ms("action")


func _is_valid_main_slot(socket_num: int, grid_idx: int, item_id: int) -> bool:
	if socket_num < 0 or grid_idx < 0 or item_id <= 0:
		return false
	var sp = _seat_by_socket(socket_num)
	if is_instance_valid(sp) and not _slot_occupied(sp, grid_idx):
		return false
	var main_inv = game_state.get("MAIN_inventory_by_socket")
	if not (main_inv is Array) or socket_num >= main_inv.size():
		return false
	var slots = main_inv[socket_num]
	if not (slots is Array) or grid_idx >= slots.size():
		return false
	var d = slots[grid_idx]
	if not (d is Dictionary) or d.is_empty():
		return false
	return int(d.get("item_id", -1)) == item_id and is_instance_valid(d.get("item_instance"))


## 肾上腺素已扎针但原定偷窃目标失效时的兜底顺位（参考 MoreRollers HARMLESS_ORDER：
## 优先挑最不易自坑的道具，可能退掉实弹的啤酒与翻乱已知弹的逆变器垫底）。
const HARMLESS_STEAL_ORDER := [
	ITEM_CIGARETTES, ITEM_MAGNIFIER, ITEM_PHONE, ITEM_JAMMER,
	ITEM_REMOTE, ITEM_HANDSAW, ITEM_BEER, ITEM_INVERTER,
]

func _pick_any_valid_steal(t: int, p) -> Dictionary:
	var invalid = game_state.GetPropertyInvalidItems(p)
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return {}
	var main_inv = game_state.get("MAIN_inventory_by_socket")
	if not (main_inv is Array):
		return {}
	var best := {}
	var best_rank := 999
	for q in arr:
		# 原版阵亡玩家的桌面遗留道具仍允许被肾上腺素偷取（见 MP_DeathManager / MP_UserPermissions）
		if not is_instance_valid(q) or int(q.socket_number) == t:
			continue
		var s := int(q.socket_number)
		if s < 0 or s >= main_inv.size() or not (main_inv[s] is Array):
			continue
		var slots: Array = main_inv[s]
		for i in range(slots.size()):
			if not _slot_occupied(q, i):
				continue
			var d = slots[i]
			if not (d is Dictionary) or d.is_empty() or not is_instance_valid(d.get("item_instance")):
				continue
			var iid := int(d.get("item_id", -1))
			if iid <= 0 or iid == ITEM_ADRENALINE:
				continue
			if invalid is Array and iid < invalid.size() and bool(invalid[iid]):
				continue
			var rank := HARMLESS_STEAL_ORDER.find(iid)
			if rank < 0:
				rank = 500
			if rank < best_rank:
				best_rank = rank
				best = {"socket": s, "grid": i, "item_id": iid, "score": 0.1}
	return best


func _pick_steal_target(t: int, p, prefer: int, invalid, plive: float, known0: int, hp: int, max_hp: int, shells_left: int) -> Dictionary:
	var best := {}
	var best_score := -1.0
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return best
	var main_inv = game_state.get("MAIN_inventory_by_socket")
	if not (main_inv is Array):
		return best
	var alive_count := _alive_sockets().size()
	for q in arr:
		# 与原版 GetPropertyInvalidItems 对齐：包含本场阵亡者桌上的遗留道具
		if not is_instance_valid(q) or int(q.socket_number) == t:
			continue
		var s := int(q.socket_number)
		if s < 0 or s >= main_inv.size() or not (main_inv[s] is Array):
			continue
		var slots: Array = main_inv[s]
		for i in range(slots.size()):
			if not _slot_occupied(q, i):
				continue
			var d = slots[i]
			if not (d is Dictionary) or d.is_empty() or not is_instance_valid(d.get("item_instance")):
				continue
			var iid := int(d.get("item_id", -1))
			if iid <= 0 or iid == ITEM_ADRENALINE:
				continue
			if invalid is Array and iid < invalid.size() and bool(invalid[iid]):
				continue
			var score := _steal_item_score(iid, p, plive, known0, hp, max_hp, shells_left, alive_count, prefer)
			if score <= 0.0:
				continue
			if s == prefer:
				score += 0.25
			if score > best_score:
				best_score = score
				best = {"socket": s, "grid": i, "item_id": iid, "score": score}
	return best


func _steal_item_score(item_id: int, p, plive: float, known0: int, hp: int, max_hp: int, shells_left: int, alive_count: int, prefer: int = -1) -> float:
	var s := int(p.socket_number) if is_instance_valid(p) else -1
	match item_id:
		ITEM_CIGARETTES:
			if hp >= max_hp:
				return 0.0
			return 1.25 if hp <= 1 else (0.95 if hp * 2 <= max_hp else 0.55)
		ITEM_HANDSAW:
			if bool(game_state.get("MAIN_barrel_sawed_off")):
				return 0.0
			# 确定空包或场上已无 >=2 血对手时，手锯无收益（严禁返回正底分）
			if known0 == BLANK or plive <= 0.001 or _max_alive_opponent_hp(s) < 2:
				return 0.0
			if known0 == LIVE or plive >= 0.999:
				return 1.30
			return 0.70 if plive >= 0.65 else 0.0
		ITEM_MAGNIFIER:
			if known0 != UNKNOWN or plive <= 0.01 or plive >= 0.99 or shells_left <= 1:
				return 0.0
			return 1.05
		ITEM_JAMMER:
			if shells_left <= 1 or not game_state.CheckIfJammerHasEligibleTargets(p):
				return 0.0
			return 0.90
		ITEM_INVERTER:
			if _inverted_this_shot:
				return 0.0
			# Pinky 信念弹序剩余全是空弹时，不偷逆变器，全部打自己以保下轮先手
			if String(_role(s).get("persona", "")) == "Pinky" and _believes_all_remaining_blank(s, shells_left):
				return 0.0
			if known0 == BLANK or plive <= 0.001:
				return 1.00
			if known0 == UNKNOWN and plive <= 0.30 and shells_left >= 2:
				return 0.75
			# 确定实弹或高实弹率时偷逆变器会把实弹翻空，必须返回 0.0
			return 0.0
		ITEM_BEER:
			if bool(game_state.get("MAIN_barrel_sawed_off")):
				return 0.0
			if known0 == UNKNOWN and shells_left > 1 and plive >= 0.32 and plive <= 0.70:
				return 0.75
			# 确定实/空或最后一发时偷啤酒属负收益，必须返回 0.0
			return 0.0
		ITEM_PHONE:
			if _phone_used_this_shot or not _has_unknown_phone_target(s, shells_left):
				return 0.0
			return 0.65
		ITEM_REMOTE:
			if alive_count < 3 or _remote_used_this_shot or not _remote_is_beneficial(s, prefer):
				return 0.0
			return 0.55
		_:
			return 0.0


func _item_name(item_id: int) -> String:
	match item_id:
		ITEM_HANDSAW:
			return "手锯"
		ITEM_MAGNIFIER:
			return "放大镜"
		ITEM_JAMMER:
			return "干扰器"
		ITEM_CIGARETTES:
			return "香烟"
		ITEM_BEER:
			return "啤酒"
		ITEM_PHONE:
			return "一次性电话"
		ITEM_ADRENALINE:
			return "肾上腺素"
		ITEM_INVERTER:
			return "逆变器"
		ITEM_REMOTE:
			return "遥控器"
		_:
			return "道具%d" % item_id


func _pick_target(t: int, persona: Dictionary) -> int:
	var living := []
	var arr = handler.get("instance_property_array")
	if not (arr is Array):
		return t
	for q in arr:
		if not is_instance_valid(q) or int(q.socket_number) == t:
			continue
		if int(q.health_current) <= 0:
			continue
		living.append(q)
	if living.is_empty():
		return t
	if randf() < float(persona["noise"]):
		return int(living[randi() % living.size()].socket_number)
	var best = living[0]
	var best_score := -1.0e9
	for q in living:
		var hp := float(q.health_current)
		var items := float(_inventory_used_count(q))
		var score := 0.0
		match String(persona["pick"]):
			"weakest":
				score = -hp * 2.0 + items * 0.15
			"strongest":
				score = hp * 2.0 + items * 0.40
			"threat":
				score = _threat_of(t, int(q.socket_number))
			_:
				score = randf()
		if score > best_score:
			best_score = score
			best = q
	return int(best.socket_number)


func _heartbeat() -> void:
	var sig := "%s|%s|%s|%s" % [
		game_state.get("MAIN_active_current_turn_socket"),
		game_state.get("MAIN_item_grabbing_in_progress"),
		game_state.get("MAIN_active_num_of_users_finished_item_grabbing"),
		game_state.get("MAIN_shotgun_loading_in_progress"),
	]
	if sig == _last_sig:
		return
	_last_sig = sig
	var parts := PackedStringArray()
	var arr = handler.get("instance_property_array")
	if arr is Array:
		for p in arr:
			if not is_instance_valid(p):
				continue
			var s := int(p.socket_number)
			var tag := "(DEAD)" if int(p.health_current) <= 0 else ("(JAM)" if _will_skip_next_turn(p) else "")
			parts.append(
				"s%d/%s hp=%s%s" % [
					s,
					_role(s).get("label"),
					p.health_current,
					tag,
				]
			)
	var b0 := _belief_of(int(_active_seats[0])) if not _active_seats.is_empty() else {"live": 0, "blank": 0}
	print(
		"[DRV] turn=s", game_state.get("MAIN_active_current_turn_socket"),
		" 公开余弹 ", b0["live"], "实/", b0["blank"], "空",
		" | ", "  ".join(parts)
	)
	# 各自信念：分叉程度一眼可见。数字不一样 = 有人漏记了这一枪，各记各的账。
	var books := PackedStringArray()
	for s in _active_seats:
		var sb := _belief_of(int(s))
		var missed := int(_obs_missed.get(int(s), 0))
		books.append(
			"%s %d实/%d空%s" % [
				String(_role(int(s)).get("label", "s%d" % int(s))),
				int(sb["live"]),
				int(sb["blank"]),
				("(漏%d)" % missed) if missed > 0 else "",
			]
		)
	print("[DRV] 各自信念：", "  ".join(books))


# ---------------------------------------------------------------- 观战 HUD 状态导出
const HUD_FEED_LINES := 3


## 记录一条战况到观战悬浮窗与 agent 事件流（同时保留控制台输出）。agent 模式也会记录，供外部观察。
func _note(msg: String) -> void:
	_log_event(msg)
	if not _hud_active and not _agent_enabled:
		return
	_hud_log.append(msg)
	while _hud_log.size() > 8:
		_hud_log.remove_at(0)
	_write_hud_state(true)


## 全场事件流：外部 agent 靠它知道「从上一手到这一手之间都发生了什么」。
func _log_event(text: String) -> void:
	# 旁观记录独立于 agent/HUD 开关：人类自己打的一局也要留下可复盘的流水
	_spectate_write(text)
	if not _agent_enabled and not _hud_active:
		return
	_agent_events.append({"t": _now(), "text": text})
	while _agent_events.size() > 60:
		_agent_events.remove_at(0)
	if _agent_turn_mark > _agent_events.size():
		_agent_turn_mark = 0


## 旁观记录：开桌时截断旧文件并写一行表头，之后每条事件追加一行 jsonl。
func _setup_spectate() -> void:
	if not _spectate_on:
		return
	_spectate_path = _data_dir().path_join(SPECTATE_LOG_NAME)
	var f := FileAccess.open(_spectate_path, FileAccess.WRITE)
	if f == null:
		print("[DRV] 旁观日志无法写入，已跳过：", _spectate_path)
		_spectate_path = ""
		return
	# 表头写实际场数：cfg 顶层没有 number_of_rounds（它藏在 match_customization 里），
	# 直接读 cfg 会永远写成 0，和「进入第 1 场（共 N 场）」自相矛盾。
	var rounds := _hud_total_rounds()
	var mc = cfg.get("match_customization", null)
	if mc is Dictionary and int(mc.get("number_of_rounds", 0)) > 0:
		rounds = clampi(int(mc.get("number_of_rounds", rounds)), 1, 3)
	var default_ctrl := "bot" if bool(cfg.get("human_autopilot", false)) else "human"
	f.store_line(JSON.stringify({
		"t": _now(),
		"kind": "open",
		"human_seat": int(cfg.get("human_seat", 0)),
		"human_controller": String(cfg.get("human_controller", default_ctrl)),
		"bots": cfg.get("bots", []),
		"rounds": rounds,
	}))
	f.close()
	print("[DRV] 旁观记录已开启：", _spectate_path)


## 追加一行事件。每次写完就关，游戏中途崩掉也不会丢已经记下的部分。
func _spectate_write(text: String) -> void:
	if _spectate_path == "":
		return
	var f := FileAccess.open(_spectate_path, FileAccess.READ_WRITE)
	if f == null:
		f = FileAccess.open(_spectate_path, FileAccess.WRITE)
		if f == null:
			return
	else:
		f.seek_end()
	var rnd := -1
	if is_instance_valid(game_state):
		rnd = int(game_state.get("MAIN_active_round_index"))
	f.store_line(JSON.stringify({"t": _now(), "r": rnd, "text": text}))
	f.close()


func _hud_should_hide() -> bool:
	if not is_instance_valid(game_state):
		return true
	if bool(game_state.get("MAIN_running_win_routine")):
		return true
	var rm = game_state.get("round_manager")
	if is_instance_valid(rm) and not bool(rm.get("intro_finished")):
		return true
	if is_instance_valid(inter):
		var lobby_ui = inter.get("ingame_lobby_ui")
		if is_instance_valid(lobby_ui) and bool(lobby_ui.get("viewing_ui")):
			return true
	return false


func _hud_total_rounds() -> int:
	var gv := get_node_or_null("/root/GlobalVariables")
	if is_instance_valid(gv):
		return maxi(1, int(gv.get("debug_round_index_to_end_game_at")) + 1)
	return 3


func _hud_stage_text() -> String:
	if bool(game_state.get("MAIN_shotgun_loading_in_progress")):
		return "装填弹夹"
	if bool(game_state.get("MAIN_item_grabbing_in_progress")):
		return "分发道具"
	if bool(game_state.get("MAIN_running_win_routine")):
		return "场次结算"
	return "对枪中"


func _hud_starting_health() -> int:
	var d = game_state.get("MAIN_active_round_dict")
	if d is Dictionary:
		var v := int(d.get("starting_health", -1))
		if v > 0:
			return v
	return -1


func _hud_sequence() -> Array:
	if not is_instance_valid(game_state):
		return []
	var dict = game_state.get("MAIN_active_sequence_dict")
	if not (dict is Dictionary):
		return []
	var seq = dict.get("sequence_in_shotgun")
	if not (seq is Array):
		return []
	var out := []
	for item in seq:
		out.append(String(item))
	return out


## agent 接管时，战局面板只显示「这张座位已知的那部分弹序」，
## 不把真实弹序写进 HUD 文件，免得外部程序读文件就能偷看答案。
func _hud_sequence_public() -> Array:
	if not _agent_enabled or _agent_seat < 0:
		return _hud_sequence()
	var out := []
	var t := _table_of(_agent_seat)
	for it in t:
		var v := int(it["value"])
		if v != UNKNOWN and int(it.get("flipped", 0)) % 2 == 1:
			v = BLANK if v == LIVE else LIVE
		if v == LIVE:
			out.append("live")
		elif v == BLANK:
			out.append("blank")
		else:
			out.append("unknown")
	return out


func _hud_seats_payload() -> Array:
	var out := []
	var arr = handler.get("instance_property_array")
	var by_socket := {}
	if arr is Array:
		for p in arr:
			if is_instance_valid(p):
				by_socket[int(p.socket_number)] = p
	var turn_s := int(game_state.get("MAIN_active_current_turn_socket"))
	for s in _active_seats:
		if not by_socket.has(s):
			continue
		var p = by_socket[s]
		var hp := int(p.health_current)
		if hp > 20:
			hp = _max_hp_of(p)
		out.append({
			"seat": int(s),
			"label": String(_role(s).get("label", "Bot")),
			"hp": hp,
			"max_hp": _max_hp_of(p),
			"items": _inventory_used_count(p),
			"turn": int(s) == turn_s,
			"jammed": _will_skip_next_turn(p),
			"holding": bool(p.get("is_holding_shotgun")),
			"focus": int(_focus_by_seat.get(s, -1)),
		})
	return out


func _write_hud_state(force: bool) -> void:
	if not _hud_active or _hud_state_path == "":
		return
	var cur_round := int(game_state.get("MAIN_active_round_index")) + 1
	if cur_round < 1:
		cur_round = 1
	var feed := []
	var start := maxi(0, _hud_log.size() - HUD_FEED_LINES)
	for i in range(start, _hud_log.size()):
		feed.append(_hud_log[i])
	# agent 等待外部指令时，血量/道具/feed 都不变，面板会定格。
	# 导出一个会随时间变化的等待毫秒数，让面板每 0.2 秒都有新数据可渲染。
	var agent_turn := false
	var agent_wait_ms := 0
	var rem_live := -1
	var rem_blank := -1
	if _agent_enabled and _agent_seat >= 0:
		agent_turn = int(game_state.get("MAIN_active_current_turn_socket")) == _agent_seat
		if agent_turn and _agent_deadline > 0:
			agent_wait_ms = maxi(0, _agent_deadline - _now())
		var ab := _belief_of(_agent_seat)
		rem_live = int(ab["live"])
		rem_blank = int(ab["blank"])

	var payload := {
		"visible": (not _hud_user_hidden) and (not _hud_should_hide()),
		"round": cur_round,
		"total_rounds": _hud_total_rounds(),
		"order": String(game_state.get("MAIN_active_turn_order")),
		"starting_health": _hud_starting_health(),
		"stage": _hud_stage_text(),
		"sawed_off": bool(game_state.get("MAIN_barrel_sawed_off")),
		"sequence": _hud_sequence_public(),
		"remaining_live": rem_live,
		"remaining_blank": rem_blank,
		"seats": _hud_seats_payload(),
		"feed": feed,
		"agent_enabled": _agent_enabled,
		"agent_turn": agent_turn,
		"agent_seq": _agent_seq,
		"agent_wait_ms": agent_wait_ms,
	}
	var text := JSON.stringify(payload)
	if not force and text == _hud_last_json:
		return
	_hud_last_json = text
	var f := FileAccess.open(_hud_tmp_path, FileAccess.WRITE)
	if f == null:
		return
	f.store_string(text)
	f.close()
	DirAccess.rename_absolute(_hud_tmp_path, _hud_state_path)


func _exit_tree() -> void:
	if _hud_active and _hud_state_path != "":
		var f := FileAccess.open(_hud_state_path, FileAccess.WRITE)
		if f != null:
			f.store_string("{\"visible\":false}")
			f.close()
