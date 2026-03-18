# PersonaChatter

Sneak a pseudo-human into the group chat! 
A QQ group chat plugin that imitates human behavior, with anthropomorphic decision-making and fuzzy memory.

## ✨ Features

- **Anthropomorphic Replies**: Generate natural spoken replies based on group atmosphere and user impressions.
- **Fuzzy Memory**: Record group chat history (sliding window of 20 messages) and user impressions, with impressions dynamically updated by AI.
- **User Impression System**: Store multiple nicknames, roles, titles, and custom tags for each user across different groups.
- **Self Memory**: The bot possesses its own emotions and thoughts, which are updated through interactions.
- **Group Summary & Tags**: Automatically summarize the group atmosphere and generate group tags (e.g., "Tech Geek", "Mischievous Brat").
- **Whitelist/Blacklist Support**: Act only in specified groups, or allow random surprise replies in others.

## 🔧 Configuration

The plugin is configured via the LangBot WebUI or the `manifest.yaml` file. The main configuration items are as follows:

| Configuration Item | Type | Description | Default Value |
|--------------------|------|-------------|---------------|
| `cheap_model` | LLM Model | Small model for decision-making and summarization | (Required) |
| `premium_model` | LLM Model | Large model for generating replies | (Required) |
| `persona_prompt` | Text | The bot's personality setting | "You are a tsundere but soft-hearted programmer..." |
| `bot_name` | String | The bot's primary name | "Dog Egg" |
| `bot_aliases` | Array of Strings | Other nicknames for the bot | ["Dog Second Egg"] |
| `reply_threshold` | Float | Reply willingness threshold (0-1) | 0.6 |
| `filter_mode` | Select | `whitelist` or `blacklist` | `whitelist` |
| `target_groups` | Array of Integers | List of target group IDs | [] |
| `surprise_probability` | Float | Probability of random reply in non-whitelisted groups | 0.002 |

> **Note**: `cheap_model` and `premium_model` need to be pre-configured in LangBot.

## 📝 Usage

- The plugin works automatically in active groups; no additional commands are needed.
- Control which groups the plugin is active in by modifying the whitelist/blacklist settings.
- The bot autonomously decides whether to reply and when to speak proactively based on the group chat content.

## 🚧 Current Limitations

- **QQ group only:** Currently only works in QQ group chats; private chats and other platforms are not supported.
- **Cannot fetch group card/group name:**  Due to technical limitations, the plugin cannot retrieve users' custom group cards or group names.
- **Cannot parse forwarded messages, images, videos, stickers, or voice messages:**  The plugin currently does not support reading combined forwarded messages or multimedia content. Reading chat history and images is planned for future updates.
- **Cannot claim red packets:**  The plugin does not support any red packet interactions.
- **Cannot send voice, video, images, or stickers:**  Currently cannot actively send multimedia messages. Sending images and stickers may be considered in the future.
- **Low repetition behavior:** Due to the nature of LLMs, the plugin is less inclined to repeat messages like a human might. You can try to encourage this behavior in the persona prompt.

## ⚠️ Important Notes

- **LangBot Main Program Commands No Longer Effective**  
  Commands from the LangBot main program, such as `!reset`, do not affect this plugin's operation. To completely disable the plugin in a specific group, you must remove the group ID from the plugin's whitelist (or add it to the blacklist), or disable the plugin entirely.

- **Model & Prompt Risks**  
  The plugin's output depends entirely on the configured model and personality prompt (`persona_prompt`). Inappropriate prompts or model choices may lead to unpredictable replies or even undesirable content.  
  Please conduct thorough testing before official use, choose models carefully, and ensure the prompt content aligns with your expectations.

- **Concurrency Risks**  
  This plugin performs numerous model calls and memory read/write operations in active groups, resulting in high concurrency. Adding too many groups simultaneously may cause response delays or timeouts. It is recommended to test with a small number of groups first and gradually expand after confirming stability. (Also, keep an eye on your wallet!)

## 🙏 ??

- This plugin was developed under the guidance of Artificial Intelligence, with the assistance of Unintelligent Author.

## 📄 License

Part of the LangBot plugin ecosystem.