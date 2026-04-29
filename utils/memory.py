import json
import os
from typing import Optional, Dict, Any

class FuzzyMemory:
    def __init__(self, data_dir="data", max_history_messages=20):
        self.data_dir = data_dir
        self.max_history_messages = max_history_messages
        if not os.path.exists(data_dir):
            os.makedirs(data_dir)
        
        self.log_path = os.path.join(data_dir, "chat_logs.json")
        self.impression_path = os.path.join(data_dir, "impressions.json")
        self.group_summary_path = os.path.join(data_dir, "group_summaries.json")
        self.self_memory_path = os.path.join(data_dir, "self_memory.json")

        # 内存缓存
        self.nickname_map: Dict[str, Dict[str, str]] = {}
        self.message_count: Dict[str, int] = {}

    # 读写 JSON
    def _load_json(self, path: str, default: Any = None) -> Any:
        """加载 JSON 文件，不存在则返回默认值"""
        if not os.path.exists(path):
            return default if default is not None else {}
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)

    def _save_json(self, path: str, data: Any) -> None:
        """保存 JSON 文件"""
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def get_logs(self, group_id):
        if not os.path.exists(self.log_path):
            return []
        with open(self.log_path, 'r', encoding='utf-8') as f:
            all_logs = json.load(f)
        return all_logs.get(str(group_id), [])

    # 聊天记录
    def append_log(self, group_id, sender_name, content):
        # 存入一条新消息，保持 20 条的滑动窗口
        group_id = str(group_id)
        all_logs = {}
        if os.path.exists(self.log_path):
            with open(self.log_path, 'r', encoding='utf-8') as f:
                all_logs = json.load(f)
        
        logs = all_logs.get(group_id, [])
        logs.append(f"{sender_name}: {content}")
        if len(logs) > self.max_history_messages:
            logs.pop(0) # 模糊处理：丢弃旧记忆
        all_logs[group_id] = logs
        with open(self.log_path, 'w', encoding='utf-8') as f:
            json.dump(all_logs, f, ensure_ascii=False, indent=2)

    # 获取对某个人的印象
    def _get_users_data(self) -> dict:
        """获取用户字典，自动处理可能的嵌套"""
        data = self._load_json(self.impression_path, {"users": {}})
        users = data.get("users", {})
        # 递归提取，直到最内层的用户字典
        while isinstance(users, dict) and "users" in users and len(users) == 1:
            users = users["users"]
        if not isinstance(users, dict):
            users = {}
        return users

    def _save_users_data(self, users_data: dict) -> None:
        """保存用户数据"""
        self._save_json(self.impression_path, {"users": users_data})

    def get_impression(self, user_id) -> str:
        """兼容旧接口：返回用户的整体印象字符串（如不存在返回默认）"""
        users = self._get_users_data()
        user_info = users.get(str(user_id), {})
        return user_info.get("impression", "一个普通的群友")

    def update_impression(self, user_id, new_impression: Optional[str] = None, nickname: Optional[str] = None):
        """
        更新用户的整体印象和昵称（兼容旧调用）
        注意：新代码中请优先使用专用方法 update_user_group_info 和 add_user_nickname
        """
        users = self._get_users_data()
        user_id = str(user_id)
        if user_id not in users:
            users[user_id] = {"groups": {}, "nicknames": [], "tags": {}, "impression": ""}
        if new_impression is not None:
            users[user_id]["impression"] = new_impression
        if nickname and nickname not in users[user_id].get("nicknames", []):
            users[user_id].setdefault("nicknames", []).append(nickname)
        self._save_users_data(users)

    # 用户群信息管理
    def update_user_group_info(self, user_id: str, group_id: str, group_name: str, nickname: str, permission: str, special_title: str):
        """
        更新用户在特定群的信息
        - 如果昵称变化，自动记录历史昵称
        """
        users = self._get_users_data()
        user_id = str(user_id)
        group_id = str(group_id)
        if user_id not in users:
            users[user_id] = {"groups": {}, "nicknames": [], "tags": {}, "impression": ""}
        groups = users[user_id]["groups"]
        if group_id not in groups:
            groups[group_id] = {
                "group_name": group_name,
                "nickname": nickname,
                "history_nicknames": [],
                "permission": permission,
                "special_title": special_title
            }
        else:
            old = groups[group_id]
            # 如果群名片变化，记录历史
            if old.get("nickname") != nickname and old.get("nickname"):
                old.setdefault("history_nicknames", []).append(old["nickname"])
                # 限制历史长度
                if len(old["history_nicknames"]) > 10:
                    old["history_nicknames"] = old["history_nicknames"][-10:]
            old["group_name"] = group_name
            old["nickname"] = nickname
            old["permission"] = permission
            old["special_title"] = special_title
        self._save_users_data(users)

    def get_user_group_info(self, user_id: str, group_id: str) -> dict:
        """获取用户在指定群的信息，返回字典，不存在则返回空字典"""
        users = self._get_users_data()
        user_id = str(user_id)
        group_id = str(group_id)
        return users.get(user_id, {}).get("groups", {}).get(group_id, {})

    def add_user_nickname(self, user_id: str, nickname: str):
        """添加跨群通用昵称"""
        users = self._get_users_data()
        user_id = str(user_id)
        if user_id not in users:
            users[user_id] = {"groups": {}, "nicknames": [], "tags": {}, "impression": ""}
        if nickname and nickname not in users[user_id]["nicknames"]:
            users[user_id]["nicknames"].append(nickname)
        self._save_users_data(users)
    
    def get_user_nicknames(self, user_id: str) -> list:
        """获取用户的跨群昵称列表"""
        users = self._get_users_data()
        return users.get(str(user_id), {}).get("nicknames", [])

    def get_user_tags(self, user_id: str) -> Dict[str, int]:
        """获取用户的标签及权重"""
        users = self._get_users_data()
        user_id = str(user_id)
        return users.get(user_id, {}).get("tags", {})

    def update_user_tag(self, user_id: str, tag: str, delta: int):
        """更新用户标签权重，delta 可为正负，若标签不存在则添加"""
        users = self._get_users_data()
        user_id = str(user_id)
        if user_id not in users:
            users[user_id] = {"groups": {}, "nicknames": [], "tags": {}, "impression": ""}
        tags = users[user_id].setdefault("tags", {})
        new_weight = tags.get(tag, 0) + delta
        if new_weight <= 0:
            tags.pop(tag, None)
        else:
            tags[tag] = min(new_weight, 1000)  # 上限100
        self._save_users_data(users)

    # 自我记忆
    def get_self_memory(self) -> dict:
        """获取自我记忆字典，包含 mood, last_actions, thoughts"""
        return self._load_json(self.self_memory_path, {"mood": "", "last_actions": [], "thoughts": ""})

    def update_self_memory(self, mood: Optional[str] = None, action: Optional[str] = None, thought: Optional[str] = None):
        """更新自我记忆"""
        data = self.get_self_memory()
        if mood is not None:
            data["mood"] = mood
        if thought is not None:
            data["thoughts"] = thought
        if action:
            data.setdefault("last_actions", []).append(action)
            if len(data["last_actions"]) > 10:
                data["last_actions"].pop(0)
        self._save_json(self.self_memory_path, data)

    # 群总结和群标签
    def get_group_summary(self, group_id: str) -> str:
        """获取群总结文本，兼容旧接口"""
        data = self._load_json(self.group_summary_path, {})
        group_id = str(group_id)
        return data.get(group_id, {}).get("summary", "暂无群聊总结")

    def get_group_atmosphere(self, group_id: str) -> str:
        """获取群聊近期氛围，默认 casual"""
        data = self._load_json(self.group_summary_path, {})
        return data.get(str(group_id), {}).get("atmosphere", "casual")


    def update_group_summary_and_atmosphere(self, group_id: str, summary: str, atmosphere: str):
        """同时更新群总结和氛围"""
        data = self._load_json(self.group_summary_path, {})
        gid = str(group_id)
        if gid not in data:
            data[gid] = {"summary": "", "tags": {}, "atmosphere": "casual"}
        data[gid]["summary"] = summary
        # 验证氛围值合法性
        if atmosphere in ["serious", "casual", "angry", "sad"]:
            data[gid]["atmosphere"] = atmosphere
        else:
            data[gid]["atmosphere"] = "casual"
        self._save_json(self.group_summary_path, data)

    def update_group_summary(self, group_id: str, summary: str):
        """兼容旧接口，只更新总结，氛围不变"""
        data = self._load_json(self.group_summary_path, {})
        gid = str(group_id)
        if gid not in data:
            data[gid] = {"summary": "", "tags": {}, "atmosphere": "casual"}
        data[gid]["summary"] = summary
        self._save_json(self.group_summary_path, data)

    def get_group_tags(self, group_id: str) -> Dict[str, int]:
        """获取群标签及权重"""
        data = self._load_json(self.group_summary_path, {})
        group_id = str(group_id)
        return data.get(group_id, {}).get("tags", {})

    def update_group_tag(self, group_id: str, tag: str, delta: int):
        """更新群标签权重"""
        data = self._load_json(self.group_summary_path, {})
        group_id = str(group_id)
        if group_id not in data:
            data[group_id] = {"summary": "", "tags": {}}
        tags = data[group_id].setdefault("tags", {})
        new_weight = tags.get(tag, 0) + delta
        if new_weight <= 0:
            tags.pop(tag, None)
        else:
            tags[tag] = min(new_weight, 1000)
        self._save_json(self.group_summary_path, data)

    # 标签衰减
    def decay_all_tags(self, decay_rate: int = 1):
        """定期衰减所有用户和群的标签权重，可定时调用"""
        # 用户标签衰减
        users = self._get_users_data()
        changed = False
        for uid, uinfo in users.items():
            tags = uinfo.get("tags", {})
            to_remove = []
            for tag, weight in tags.items():
                new_weight = weight - decay_rate
                if new_weight <= 0:
                    to_remove.append(tag)
                else:
                    tags[tag] = new_weight
            for tag in to_remove:
                del tags[tag]
            if to_remove:
                changed = True
        if changed:
            self._save_users_data(users)

        # 群标签衰减
        groups = self._load_json(self.group_summary_path, {})
        changed_group = False
        for gid, ginfo in groups.items():
            if isinstance(ginfo, dict):
                tags = ginfo.get("tags", {})
                to_remove = []
                for tag, weight in tags.items():
                    new_weight = weight - decay_rate
                    if new_weight <= 0:
                        to_remove.append(tag)
                    else:
                        tags[tag] = new_weight
                for tag in to_remove:
                    del tags[tag]
                if to_remove:
                    changed_group = True
        if changed_group:
            self._save_json(self.group_summary_path, groups)
    
    # 昵称映射方法
    def update_nickname_map(self, group_id, user_id, nickname):
        group_id = str(group_id)
        if group_id not in self.nickname_map:
            self.nickname_map[group_id] = {}
        self.nickname_map[group_id][nickname] = str(user_id)

    def get_user_id_by_nickname(self, group_id, nickname):
        return self.nickname_map.get(str(group_id), {}).get(nickname)

    # 消息计数
    def increment_message_count(self, group_id):
        group_id = str(group_id)
        self.message_count[group_id] = self.message_count.get(group_id, 0) + 1
        return self.message_count[group_id]