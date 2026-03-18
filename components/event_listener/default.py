from __future__ import annotations

from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import events, context
from langbot_plugin.api.entities.builtin.platform import message as platform_message
from langbot_plugin.api.entities.builtin.provider import message as provider_message
import logging
import asyncio
import random
import os
import sys
import time
import re
import aiohttp

# 导入项目根目录下的 utils 模块
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
try:
    from utils.memory import FuzzyMemory
except ImportError:
    from memory import FuzzyMemory

logger = logging.getLogger(__name__)

def filter_thinking(text):
    """移除常见的思考标记"""
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL)
    text = re.sub(r'\[思考\].*?\[/思考\]', '', text, flags=re.DOTALL)
    return text.strip()

class DefaultEventListener(EventListener):

    async def initialize(self):
        await super().initialize()
        self.memory = FuzzyMemory()
        self.pending_tasks = {}         # key: f"{group_id}_{user_id}"  value: {task, content_list, image_urls, is_at_me, ...}     待处理任务队列
        self.lock = asyncio.Lock()      # 防止并发修改
        self.last_reply_time = {}       # CD
        self.background_tasks = set()   # 跟踪所有后台任务
        self.cleanup_interval = 90     # 清理间隔（秒）
        logger.info("[PersonaChatter] 伪人插件启动成功。")

        # 新增：启动定期清理后台任务
        asyncio.create_task(self._periodic_cleanup())

        @self.handler(events.GroupMessageReceived)
        async def handle_group_msg(event_context: context.EventContext):
            config = self.plugin.get_config()
            event = event_context.event
            
            # 提取基础字段
            group_id = str(event.launcher_id)
            user_id = str(event.sender_id)

            bot_uuid = await event_context.get_bot_uuid()
            bot_info = await self.plugin.get_bot_info(bot_uuid)
            self_id = str(bot_info.get("adapter_runtime_values", {}).get("bot_account_id", ""))

            # 获取基础昵称
            base_sender_name = "群友"
            if hasattr(event.message_event, 'sender'):
                sender = event.message_event.sender
                if hasattr(sender, 'member_name') and sender.member_name:
                    base_sender_name = sender.member_name
                elif isinstance(sender, dict):
                    base_sender_name = sender.get('member_name') or "群友"
                else:
                    base_sender_name = getattr(sender, 'member_name', None) or "群友"
            else:
                # 某些平台可能直接把发送者信息放在 event 上
                base_sender_name = getattr(event, 'sender_name', None) or "群友"

            # 获取消息ID（不同平台字段不同）
            message_event = event.message_event
            message_id = None
            if hasattr(message_event, 'id'):
                message_id = message_event.id
            elif hasattr(message_event, 'message_id'):
                message_id = message_event.message_id
            elif hasattr(message_event, 'msg_id'):
                message_id = message_event.msg_id

            # 名单判定
            f_mode = config.get("filter_mode", "whitelist")
            t_groups = config.get("target_groups", [])
            is_active = (group_id in t_groups) if f_mode == "whitelist" else (group_id not in t_groups)

            # 消息链解析逻辑开始
            is_at_me = False
            full_content = ""
            image_urls = []
            
            for element in event.message_chain:
                if hasattr(element, 'text') and element.text:
                    full_content += element.text
                elif isinstance(element, platform_message.Plain):
                    full_content += element.text
                elif isinstance(element, platform_message.At):
                    if str(element.target) == self_id:
                        is_at_me = True
                        full_content += "[@我]"
                    else:
                        full_content += f"[@用户:{element.target}]"
                elif isinstance(element, platform_message.Image):
                    url = getattr(element, 'url', None)
                    if url:
                        image_urls.append(url)
                        full_content += "[图片]"
                    else:
                        full_content += "[表情]"

            if not full_content.strip():
                full_content = "[发送了不支持的内容或纯表情]"

            # 分流逻辑
            if not is_active:
                surprise_prob = config.get("surprise_probability", 0)
                if is_at_me or random.random() < surprise_prob:
                    return 
                else:
                    event_context.prevent_default()
                    return
            

            

            # 尝试获取群名片
            sender_name = base_sender_name  # 先赋值为基础昵称
            try:
                adapter = None
                # ... 原有的 adapter 获取代码 ...
                card = None
                if adapter:
                    card = await self.get_member_card(adapter, group_id, user_id)
                else:
                    card = await self.get_member_card_http(group_id, user_id)  # 进入HTTP分支

                if card:  # 如果 card 非空字符串，则使用；否则保持 base_sender_name
                    sender_name = card
            except Exception as e:
                logger.debug(f"获取群名片失败: {e}")
                # 保持 sender_name = base_sender_name

            # 获取群名称
            group_name = await self.get_group_info_http(group_id) or event.message_event.group.name

            # 获取权限和头衔（从 sender 对象）
            sender = event.message_event.sender
            permission = getattr(sender, 'permission', 'MEMBER')
            special_title = getattr(sender, 'special_title', '')

            # 更新用户群信息
            self.memory.update_user_group_info(
                user_id=user_id,
                group_id=group_id,
                group_name=group_name,
                nickname=sender_name,
                permission=permission,
                special_title=special_title
            )

            # 添加跨群通用昵称
            self.memory.add_user_nickname(user_id, sender_name)

            # 更新昵称映射（用于 @ 查找）
            self.memory.update_nickname_map(group_id, user_id, sender_name)

            event_context.prevent_default()

            # 群总结
            msg_count = self.memory.increment_message_count(group_id)
            if msg_count % 20 == 0:
                self._run_task(self.update_group_summary(group_id), timeout=300)

            # 快速决策：只有可能值得回复的消息才进入等待队列
            quick_score = await self.quick_decision(
                content=full_content,
                is_at_me=is_at_me,
                image_urls=image_urls,
                group_id=group_id,
                user_id=user_id,
                config=config
            )
            if quick_score < 0.4:
                # 分数太低，完全忽略（不进入等待）
                return
            key = f"{group_id}_{user_id}"
            async with self.lock:
                if key in self.pending_tasks:
                    # 已有等待任务：取消旧任务，合并消息
                    old_info = self.pending_tasks[key]
                    old_info["task"].cancel()
                    # 合并内容
                    old_info["content_list"].append(full_content)
                    old_info["image_urls"].extend(image_urls)
                    old_info["is_at_me"] = old_info["is_at_me"] or is_at_me
                    # 更新最后消息ID
                    old_info["last_message_id"] = message_id
                    # 重置定时器
                    new_task = asyncio.create_task(
                        self.delayed_process(key, old_info)
                    )
                    old_info["task"] = new_task
                else:
                     # 新建等待任务，存储必要信息（不存 event_context）
                    content_list = [full_content]
                    task_info = {
                        "content_list": content_list,
                        "image_urls": image_urls.copy(),
                        "is_at_me": is_at_me,
                        "group_id": group_id,
                        "user_id": user_id,
                        "sender_name": sender_name,
                        "bot_uuid": bot_uuid,          # 提前获取并存储
                        "launcher_type": "group",       # 固定为群聊
                        "launcher_id": group_id,
                        "last_message_id": message_id,
                        "created_at": time.time()
                    }
                    task = asyncio.create_task(
                        self.delayed_process(key, task_info)
                    )
                    task_info["task"] = task
                    self.pending_tasks[key] = task_info

    # ---------- 快速决策函数（基于简单规则） ----------
    async def quick_decision(self, content, group_id, user_id, is_at_me, image_urls, config):
        """返回 0~1 的分数，决定是否值得进入等待队列"""
        # 被@直接高分
        if is_at_me:
            return 1.0
        # 有图片也可能有价值
        if image_urls:
            return 0.8
        # 消息长度太短（少于3字）且不包含特殊内容，可能只是“嗯”、“好”
        if len(content) < 3:
            return 0.4
        # 其他情况
        return 0.5

    # ---------- 延迟处理任务 ----------
    async def delayed_process(self, key, task_info):
        """等待指定时间后，用合并后的完整消息调用原来的处理逻辑"""
        config = self.plugin.get_config()
        wait_time = config.get("wait_seconds", 5)  # 可配置，默认4秒
        try:
            await asyncio.sleep(wait_time)
        except asyncio.CancelledError:
            # 任务被取消，说明用户又发了新消息，什么都不做
            return

        async with self.lock:
            if key not in self.pending_tasks:
                return  # 可能已经被清理
            # 从 pending_tasks 中移除该任务
            data = self.pending_tasks.pop(key)

        # 合并消息内容
        content_list = data["content_list"]
        full_content = " ".join(content_list)  # 用空格连接多条消息
        image_urls = data["image_urls"]
        is_at_me = data["is_at_me"]

        # 调用原有的处理逻辑（现在用合并后的完整消息）
        await self.process_persona_logic(
            group_id=data["group_id"],
            user_id=data["user_id"],
            sender_name=data["sender_name"],
            content=full_content,
            image_urls=image_urls,
            is_at_me=is_at_me,
            bot_uuid=data["bot_uuid"],
            launcher_type=data["launcher_type"],
            launcher_id=data["launcher_id"],
            last_message_id=data.get("last_message_id")
        )

    # 决策树
    async def process_persona_logic(self, group_id, user_id, sender_name, content, image_urls, is_at_me, bot_uuid, launcher_type, launcher_id, last_message_id=None):
        config = self.plugin.get_config()
        bot_name = config.get("bot_name", "狗蛋")
        bot_aliases = config.get("bot_aliases", ["狗二蛋"])
        # 确保 bot_name 在别名列表中
        if bot_name not in bot_aliases:
            bot_aliases.append(bot_name)

        # 冷却检查
        now = time.time()
        cooldown = config.get("cooldown_seconds", 30)  # 可配置冷却时间
        if group_id in self.last_reply_time and now - self.last_reply_time[group_id] < cooldown:
            return

        cheap_model = config.get("cheap_model")
        history = self.memory.get_logs(group_id)
        group_summary = self.memory.get_group_summary(group_id)     # 群氛围总结

        # 获取用户相关数据
        impression = self.memory.get_impression(user_id)                     # 整体印象（字符串）
        user_group_info = self.memory.get_user_group_info(user_id, group_id) # 当前群信息
        permission = user_group_info.get('permission', 'MEMBER')
        special_title = user_group_info.get('special_title', '')
        user_tags = self.memory.get_user_tags(user_id)                        # 标签字典
        user_nicknames = self.memory.get_user_nicknames(user_id)              # 跨群昵称列表

        # ---------- 获取群标签 ----------
        group_tags = self.memory.get_group_tags(group_id)

        # ---------- 获取自我记忆 ----------
        self_memory = self.memory.get_self_memory()
        mood = self_memory.get('mood', '')
        thoughts = self_memory.get('thoughts', '')
        last_actions = self_memory.get('last_actions', [])

        # ---------- 构建决策提示词 ----------
        decision_prompt = f"""
你现在是群里的真实群友，你的名字是{bot_name}（别人可能叫你{', '.join(bot_aliases)}），你必须表现得和人类（真人）参与群聊时的反应一模一样。你的人设为:[{config.get('persona_prompt')}]。
当前自我情绪: {mood}，最近想法: {thoughts}
群聊整体氛围: {group_summary}
群聊标签: {', '.join([f'{tag}({weight})' for tag, weight in group_tags.items()])}
近期聊天记忆: {history}
对 {sender_name} 的印象: {impression}
{sender_name} 的职位: {permission}，头衔: {special_title}
对 {sender_name} 的标签: {', '.join([f'{tag}({weight})' for tag, weight in user_tags.items()])}
{sender_name} 用过的昵称: {', '.join(user_nicknames) if user_nicknames else '暂无'}
收到消息: "{sender_name}: {content}"
是否被艾特: {"是" if is_at_me else "否"}
是否包含图片数据: {"有，请解析并描述" if image_urls else "没有图片数据，此时图片描述字段必须填写“无”，不得虚构任何内容！"}
你要结合上下文、当前氛围判断群友在聊什么，结合自己的情绪状态，以合适的方式加入话题。
不要搞错群友谁是谁，也要结合上下文判断清楚群友在说谁，不要闹出群友明明在说别人你却觉得他是在说你自己的乌龙。
如果发现群友在聊一些专业性内容例如程序、工程、游戏、艺术、技术等等，先联网搜一下关键词判断他们在聊什么话题再参与。

请按以下格式输出，用 | 分隔：
【回复意愿分数(0~1)】|【图片描述(无图片填"无")】|【更新后的印象】|【是否引用(是/否)】|【标签更新】

其中【标签更新】格式为：标签1+10,标签2-1,标签3+5 （多个用逗号分隔）每次聊天与这个标签有关就+5~10分，无关就-1分，满分1000分时不再增加
其中【回复意愿分数】要综合考虑：
- 被@了 → 分数+0.3
- 对方在询问或吐槽 → 适当加分
- 话题严肃（如工作、争吵、重要通知）→ 分数降低，最好不插嘴
- 近期你已连续回复多次 → 分数降低，避免刷屏
- 如果消息本身是废话/表情/单字 → 分数降低

示例格式：
0.4|无|老爱发图但没营养|否
"""

        msgs = [provider_message.Message(role="user", content=[
            provider_message.ContentElement(type="text", text=decision_prompt)
        ])]
        for url in image_urls:
            msgs[0].content.append(provider_message.ContentElement(type="image_url", image_url=url))

        try:
            # res_msg = await self.plugin.invoke_llm(cheap_model, msgs)
            # res_text = res_msg.content if hasattr(res_msg, 'content') else str(res_msg)
            # 设置超时时间（例如 60 秒），可以从配置读取，这里先用固定值
            try:
                # 设置超时时间（例如 60 秒），可以从配置读取，这里先用固定值
                timeout = config.get("decision_timeout", 90)  # 如果配置中有 decision_timeout 则使用（当然现在没有）
                res_msg = await asyncio.wait_for(
                    self.plugin.invoke_llm(cheap_model, msgs),
                    timeout=timeout
                )
                res_text = res_msg.content if hasattr(res_msg, 'content') else str(res_msg)
            except asyncio.TimeoutError:
                logger.error(f"决策模型 {cheap_model} 调用超时（{timeout}秒），跳过本次回复")
                return
            except Exception as e:
                logger.error(f"决策模型调用失败: {e}")
                return
            res_text = filter_thinking(res_text)
            res_text = res_text.replace('```', '').replace('json', '').strip()
            res_text = res_text.replace('分数|图片描述|新印象', '').strip()
            
            parts = [p.strip() for p in res_text.split('|') if p.strip()]
            score, img_desc, new_imp = 0.0, "无", "普通群友"
            should_quote = "否"  # 默认值
            tag_updates = ""
            
            for p in parts:
                try:
                    score = float(p)
                    idx = parts.index(p)
                    if len(parts) > idx + 1:
                        img_desc = parts[idx+1]
                    if len(parts) > idx + 2:
                        new_imp = parts[idx+2]
                    if len(parts) > idx + 3:
                        should_quote = parts[idx+3].strip().lower()
                    if len(parts) > idx + 4:
                        tag_updates = parts[idx+4].strip()   # 标签更新
                    break
                except ValueError:
                    continue

            # 判断是否引用
            quote_origin = should_quote in ("是", "yes", "true")

            # 如果没有图片，强制图片描述为"无"
            if not image_urls:
                img_desc = "无"

            # 处理标签更新
            if tag_updates:
                for item in tag_updates.split(','):
                    item = item.strip()
                    if not item:
                        continue
                    # 匹配标签名和数字（例如 "可爱+1" 或 "话痨-0.1"）
                    match = re.match(r'^([^+-]+)([+-])(\d+)$', item)
                    if match:
                        tag_name = match.group(1).strip()
                        operator = match.group(2)
                        delta = int(match.group(3))
                        if operator == '-':
                            delta = -delta
                        # 调用 memory 方法更新用户标签
                        self.memory.update_user_tag(user_id, tag_name, delta)

            # 更新记忆和印象
            self.memory.append_log(group_id, sender_name, f"{content} (视觉:{img_desc})")
            if new_imp and new_imp != "普通群友":
                old_imp = self.memory.get_impression(user_id)
                if new_imp != old_imp:
                    self.memory.update_impression(user_id, new_impression=new_imp)

            # 如果分数达到阈值，生成回复
            if score >= config.get("reply_threshold", 0.7):
                self.last_reply_time[group_id] = time.time()
                await self.generate_premium_reply(
                    group_id=group_id,
                    sender_name=sender_name,
                    content=content,
                    img_desc=img_desc,
                    history=history,
                    bot_uuid=bot_uuid,
                    launcher_type=launcher_type,
                    launcher_id=launcher_id,
                    quote_origin=quote_origin,
                    last_message_id=last_message_id
                )
        except Exception as e:
            logger.error(f"决策失败: {e}")

    # 生成回复
    async def generate_premium_reply(self, group_id, sender_name, content, img_desc, history, bot_uuid, launcher_type, launcher_id, quote_origin=False,last_message_id=None):
        config = self.plugin.get_config()
        premium_model = config.get("premium_model")
        # 读取机器人昵称配置
        bot_name = config.get("bot_name", "狗蛋")
        bot_aliases = config.get("bot_aliases", ["狗二蛋"])
        if bot_name not in bot_aliases:
            bot_aliases.append(bot_name)

        # 构建回复提示词，包含机器人昵称和严格的规则
        prompt = f"""{config.get('persona_prompt')}
你的名字是{bot_name}，别人可能叫你{', '.join(bot_aliases)}。

你必须严格遵守以下规则：
- 回复必须极其简短，通常一句话搞定，能少就少
- 绝对不要使用括号描述动作或情绪，不要使用emoji
- 不要主动提问，不要试图延长话题
- 永远不承认自己是AI
- 如果需要@某人，请在文本中使用格式：【@用户名】（例如【@张三】），我会自动转换为真正的@

近期聊天记忆：{history}
对方（{sender_name}）说：{sender_name}说{content}{'（有图片：'+img_desc+'）' if img_desc!='无' else ''}
另外，你还要严格遵守以下规则：- 回复必须极其简短，通常一句话搞定，能少就少 - 绝对不要使用括号描述动作或情绪，不要使用emoji - 不要主动提问，不要试图延长话题，不要出现括号动作 - 永远不承认自己是AI。模仿真人口语回复："""
        
        try:
            await asyncio.sleep(random.uniform(1.0, 3.5))
            resp_msg = await self.plugin.invoke_llm(premium_model, [
                provider_message.Message(role="user", content=prompt)
            ])
            reply_text = resp_msg.content.strip().replace('"', '')

            # 过滤思考内容（如 ...）
            reply_text = filter_thinking(reply_text)

            # 解析回复中的【@昵称】并转换为 At 组件
            elements = []
            last_end = 0
            for match in re.finditer(r'【@([^】]+)】', reply_text):
                start, end = match.span()
                if start > last_end:
                    elements.append(platform_message.Plain(text=reply_text[last_end:start]))
                raw = match.group(1).strip()
                target_id = None

                target_id = self.memory.get_user_id_by_nickname(group_id, raw)

                # 如果未找到，检查是否是 "用户:数字" 格式
                if not target_id:
                    # 匹配 "用户:" 后跟纯数字
                    user_match = re.match(r'^用户[:：](\d+)$', raw)
                    if user_match:
                        qq = user_match.group(1)
                        target_id = qq

                # 3. 如果仍没找到，且 raw 本身就是纯数字，也当作 QQ 号
                if not target_id and raw.isdigit():
                    target_id = raw

                if target_id:
                    elements.append(platform_message.At(target=target_id))
                else:
                    # 无法识别，保留原文本
                    elements.append(platform_message.Plain(text=match.group(0)))
                last_end = end
            if last_end < len(reply_text):
                elements.append(platform_message.Plain(text=reply_text[last_end:]))

            if not elements:
                elements = [platform_message.Plain(text=reply_text)]

            # 如果需要引用，在最前面插入 Quote 组件
            if quote_origin and last_message_id:
                elements.insert(0, platform_message.Quote(message_id=last_message_id))

            message_chain = platform_message.MessageChain(elements)

            await self.plugin.send_message(
                bot_uuid=bot_uuid,
                target_type=launcher_type,
                target_id=launcher_id,
                message_chain=message_chain
            )
            self.memory.append_log(group_id, "我", reply_text)
            self._run_task(self.update_self_reflection(group_id, sender_name, content, reply_text), timeout=120)
        except Exception as e:
            logger.error(f"回复失败: {e}")
    
    # 获取群名片（实在是办不到了先塞里面吧不管了
    async def get_member_card_http(self, group_id, user_id):
        """通过 HTTP 获取群名片（带详细日志）"""
        base_url = "http://127.0.0.1:3000"
        url = f"{base_url}/get_group_member_info"
        params = {
            "group_id": int(group_id),
            "user_id": int(user_id),
            "no_cache": "true"
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, timeout=10) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get('retcode') == 0:
                            member_info = data.get('data', {})
                            card = member_info.get('card')
                            return card  # 注意：card 可能为空字符串，由调用者决定是否使用
                        else:
                            logger.warning(f"[群名片] API 返回错误, retcode={data.get('retcode')}")
                    else:
                        logger.warning(f"[群名片] HTTP 非200响应: {resp.status}")
        except asyncio.TimeoutError:
            logger.error("[群名片] 请求超时 (10秒)")
        except aiohttp.ClientError as e:
            logger.error(f"[群名片] 网络请求异常: {e}")
        except Exception as e:
            logger.error(f"[群名片] 未知异常: {e}", exc_info=True)
        return None

    async def get_group_info_http(self, group_id):
        """通过 HTTP 获取群信息（返回群名），失败返回 None"""
        base_url = "http://127.0.0.1:3000"
        url = f"{base_url}/get_group_info"
        params = {
            "group_id": int(group_id),
            "no_cache": "true"   # 关键修改：布尔值改为字符串
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, timeout=10) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get('retcode') == 0:
                            group_info = data.get('data', {})
                            group_name = group_info.get('group_name')
                            return group_name
                        else:
                            logger.warning(f"[群信息] API 返回错误, retcode={data.get('retcode')}")
                    else:
                        logger.warning(f"[群信息] HTTP 非200响应: {resp.status}")
        except asyncio.TimeoutError:
            logger.error("[群信息] 请求超时 (10秒)")
        except aiohttp.ClientError as e:
            logger.error(f"[群信息] 网络请求异常: {e}")
        except Exception as e:
            logger.error(f"[群信息] 未知异常: {e}", exc_info=True)
        return None
    
    # ---------- 新增：自我反思 ----------
    async def update_self_reflection(self, group_id, sender_name, received_content, replied_content):
        try:
            config = self.plugin.get_config()
            cheap_model = config.get("cheap_model")
            self_memory = self.memory.get_self_memory()
            mood = self_memory.get('mood', '平静')
            thoughts = self_memory.get('thoughts', '无')

            prompt = f"""
当前自我感受: {mood}
最近想法: {thoughts}
刚才在群 {group_id} 中，{sender_name} 说: {received_content}
你回复了: {replied_content}
请根据这次互动，用一句话总结你现在的情绪和新的想法。
格式: 情绪|新想法
"""
            msgs = [provider_message.Message(role="user", content=prompt)]
            res = await self.plugin.invoke_llm(cheap_model, msgs)
            text = res.content.strip()
            if '|' in text:
                new_mood, new_thought = text.split('|', 1)
                self.memory.update_self_memory(mood=new_mood.strip(), thought=new_thought.strip())
            else:
                self.memory.update_self_memory(thought=text)
            self.memory.update_self_memory(action=f"在群{group_id}回复了{sender_name}")
        except Exception as e:
            logger.error(f"自我反思失败: {e}")
            
    async def update_group_summary(self, group_id):
        """异步更新群聊氛围总结"""
        try:
            config = self.plugin.get_config()
            cheap_model = config.get("cheap_model")
            logs = self.memory.get_logs(group_id)
            if not logs:
                return
            # 获取当前的总结（可能是默认值或旧总结）
            current_summary = self.memory.get_group_summary(group_id)

            # 取最近20条消息作为总结素材
            recent_logs = logs[-20:]
            prompt = f"""
当前群聊总结：{current_summary}
根据以下最近群聊记录：{chr(10).join(recent_logs)}
请根据这些新消息，对之前的总结进行适当的更新或调整。总结应保持简洁，300字以内即可，涵盖聊天氛围、常聊话题、成员关系等。
新的总结：
"""
            msgs = [provider_message.Message(role="user", content=prompt)]
            res = await self.plugin.invoke_llm(cheap_model, msgs)
            summary = res.content.strip()
            self.memory.update_group_summary(group_id, summary)
        except Exception as e:
            logger.error(f"更新群总结失败: {e}")

    async def _periodic_cleanup(self):
        """定期清理已完成的后台任务和过期的待处理任务"""
        while True:
            await asyncio.sleep(self.cleanup_interval)
            # 清理后台任务
            done = {t for t in self.background_tasks if t.done()}
            self.background_tasks -= done
            if done:
                logger.debug(f"清理 {len(done)} 个后台任务，剩余 {len(self.background_tasks)}")

            # 清理过期的待处理任务（pending_tasks）
            now = time.time()
            expired_keys = []
            # 从配置获取等待时间，若没有则默认 10 秒
            wait_time = self.plugin.get_config().get("wait_seconds", 10)
            async with self.lock:
                for key, info in list(self.pending_tasks.items()):
                    created_at = info.get("created_at", now)
                    # 如果任务存在时间超过 wait_time + 20 秒，则认为已过期
                    if now - created_at > wait_time + 20:
                        expired_keys.append(key)
                        info["task"].cancel()
                        del self.pending_tasks[key]
                if expired_keys:
                    logger.debug(f"清理 {len(expired_keys)} 个过期待处理任务")

    def _run_task(self, coro, timeout=None):
        """启动一个带超时管理的后台任务，并自动跟踪"""
        async def task_wrapper():
            try:
                if timeout:
                    await asyncio.wait_for(coro, timeout=timeout)
                else:
                    await coro
            except asyncio.TimeoutError:
                logger.warning(f"任务 {coro.__name__} 超时 ({timeout}s)")
            except Exception as e:
                logger.error(f"任务 {coro.__name__} 异常: {e}")

        task = asyncio.create_task(task_wrapper())
        self.background_tasks.add(task)
        task.add_done_callback(self.background_tasks.discard)  # 完成时自动移除
        return task

    async def shutdown(self):
        """插件关闭时清理待处理任务"""
        async with self.lock:
            for key, info in list(self.pending_tasks.items()):
                info["task"].cancel()
            self.pending_tasks.clear()
        await super().shutdown()