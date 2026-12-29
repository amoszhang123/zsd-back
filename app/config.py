from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "factory"
    app_env: str = "development"
    app_debug: bool = True
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    # 启动时是否自动灌演示数据（orders 表为空才灌）。默认关闭：
    # 开着的话任何一次清空数据库都会在下次重启/热重载时被 24 张演示工单覆盖回来。
    # 需要演示数据时在 .env 里写 AUTO_SEED=true。
    auto_seed: bool = False

    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_user: str = "root"
    db_password: str = ""
    db_name: str = "factory_erp"

    # 上传文件（目前只有成本发票图）的落盘根目录。
    # 容器里是 /app/uploads，compose 把宿主机 /opt/zsd-back/uploads 挂上去 ——
    # 容器重建不影响文件，但**备份脚本必须一起备份这个目录**，否则库恢复了图没了。
    # 相对路径按「项目根目录」解析（不是 cwd），本机从任何目录启动都指向同一处。
    upload_dir: str = "uploads"

    wx_appid: str = ""
    wx_app_secret: str = ""
    mp_mock_phone: str = ""

    # 小程序提审用的「固定验证码登录」。默认关闭：关闭时 /mp/sms-code 与
    # /mp/sms-login 直接返回 404，外部看来这两个接口根本不存在。
    # 只有在 开关打开 + 手机号精确匹配 + 验证码精确匹配 三个条件同时成立时才签发
    # token，且错误文案统一，不能让调用方区分「这个号没开通」和「码不对」——
    # 否则等于把白名单里的手机号告诉了对方。
    mp_sms_test_enabled: bool = False

    # ---- 合同导入的 AI 兜底 ----
    # 规则认不出表头时才调用，且只发头部 10 行（抬头 + 列名），
    # 明细的价格数量一条都不出网。
    # 留空则完全跳过 AI：导入功能照常可用，只是新模板要手工确认列。
    # 默认指向国内模型，客户数据不出境；换别家改 base_url 即可（OpenAI 兼容接口）。
    # 腾讯位置服务 key（考勤打卡点「地址转坐标」用）。
    # 留空则页面上按地址定位不可用，但仍可用「用我的当前位置」取坐标。
    tmap_key: str = ""

    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"

    # ---- 备用文本模型：GPT（OpenAI 兼容接口） ----
    # 后台「系统管理 → 系统配置」可以在 DeepSeek / GPT 6.3 之间切换；
    # 切换只改数据库里的当前服务商，不重启容器。这里配 GPT 的 Key / 地址 / 模型名。
    # 若走代理网关，把 GPT_BASE_URL 改成网关地址即可。
    gpt_api_key: str = ""
    gpt_base_url: str = "https://api.openai.com/v1"
    gpt_model: str = "gpt-6.3"

    # ---- AI 报价 / 图纸出程序（同一个 DeepSeek key，一期只开了报价） ----
    # 总开关默认关：填好 LLM_API_KEY 后要在 .env 显式写 AI_ENABLED=true 并
    # docker compose up -d 才生效（restart 不会重读 env_file）。
    # 关掉时所有 AI 接口返回「未启用」、worker 把已排队任务标 failed，其它功能不受影响。
    ai_enabled: bool = False
    # ---- AI 拍照记账（小程序经营管理：发票/小票/工资单照片 → 自动填单） ----
    # 独立开关，默认关；需同时 AI_ENABLED=true 且已配 LLM_API_KEY。
    # 模型用 DeepSeek 多模态视觉模型（与文本模型 llm_model 分开配置）。
    ai_ocr_enabled: bool = False
    vision_model: str = "deepseek-flash"
    # 分项开关：总开关打开后才看这两个
    ai_quote_enabled: bool = True
    ai_program_enabled: bool = False
    # 谷时空闲时段自动批量入队（图纸出程序）：独立开关，默认关。
    # 先手动点几张验证 AI 产物，确认后再改 true 放开；否则一开 AI_PROGRAM_ENABLED
    # 当晚就会把空闲批次的 20 张一起排上。
    ai_program_auto_enabled: bool = False
    # 每日 token 上限（0 = 不限，只记账；先观察几天再定）
    ai_daily_token_limit: int = 0
    # 单任务 token 上限（prompt+completion 合计）：防止 Agent 陷入死循环把账单打爆。
    # 按 30 轮 × 6 万字符上下文估算每轮约 5~7 万 token，100 万约合 15~20 轮。
    ai_job_token_limit: int = 1_000_000
    # 中国法定节假日（YYYY-MM-DD，逗号分隔），用于判断峰谷时段。
    # 高峰 = 周一至周五（不含这些日期）09:00-12:00、14:00-18:00（北京时间），
    # 其余时间（工作日午休、18:00 后到次日 9:00、周末、法定节假日全天）为空闲。
    # 调休与年度公告都会变，每年手动更新一次；留空只按周一到周五判断。
    ai_cn_holidays: str = ""
    # worker 轮询间隔与单次 LLM 请求超时（秒）
    ai_worker_poll_seconds: float = 3.0
    ai_request_timeout: float = 90.0

    mp_sms_test_phone: str = ""
    mp_sms_test_code: str = ""

    # 员工二维码 token 的签名密钥（见 routers/mp.py 的 _mint_qr_token）。
    # 默认值只是为了本地开发方便，**正式环境必须在 .env 里换成随机串** ——
    # 它写死在源码里，任何能看到代码的人都能伪造出任意员工的二维码。
    # 换密钥后所有已出示的二维码立即失效，员工端下次刷新会拿到新的，无需迁移。
    qr_secret: str = "factory_qr_secret"

    # —— 安全相关 ——
    # web 登录账号。格式：用户名:密码哈希:姓名:角色:岗位，多个用 ; 分隔。
    # 密码哈希用 `python -m app.make_password <明文>` 生成。
    # 不配则回落到内置默认账号（admin/admin123），启动日志会警告 —— 生产必须配。
    web_users: str = ""

    # 允许跨域访问的前端地址，逗号分隔。留空则只允许同源与本地调试地址。
    # 之前是 ["*"]，等于任何网站都能在浏览器里直接调后端。
    cors_origins: str = ""

    ship_from_company: str = "苏州展晟达精密科技有限公司"

    # 生成/打印图纸 PDF 时要抹掉的图面公司信息不在这里配置：
    # 直接取合同甲方 contracts.party_a（见 drawing_pdf.company_keywords）。
    # 下面这个字段只为兼容旧版 .env 保留，代码不再读取：BaseSettings 默认禁止
    # env_file 里出现未声明的键，服务器 .env 若还留着 DRAWING_HIDE_TEXTS 会直接
    # 启动失败。以后可安全删除（同时删掉 .env 里那一行）。
    drawing_hide_texts: str = ""

    # ---- 合同资料（图纸压缩包）的云端长期档案 ----
    # 与数据库备份用的 ossutil 是两回事：那边是运维脚本、只给 PutObject；
    # 这里是应用运行时读写 drawings/*，所以用 oss2 SDK + 独立 RAM 子账号。
    # 全部留空时功能降级为「只存本地」，上传/预览照常可用，只是没有云端副本。
    # endpoint 带协议的话 oss2 自己会处理，通常写 oss-cn-shanghai.aliyuncs.com。
    # 变量名刻意用 DRAWING_OSS_*，不能复用备份脚本的 OSS_BUCKET/OSS_PREFIX ——
    # 那套是 ossutil + db-backup 前缀、只给 PutObject；混用会把图纸写进数据库备份目录。
    drawing_oss_endpoint: str = ""
    drawing_oss_bucket: str = ""
    drawing_oss_ak: str = ""
    drawing_oss_sk: str = ""
    drawing_oss_prefix: str = "drawings"

    # ---- 百度网盘（合同资料同步）----
    # 官方开放平台 OAuth 目录授权。AppKey/SecretKey 在百度网盘开放平台控制台创建应用后获得；
    # 回调地址必须与开放平台「授权回调地址」里登记的一致（不能是 localhost，生产填公网域名）。
    # 两项留空时所有网盘接口返回「未配置」，导入合同/其它业务不受影响。
    # 功能总开关：百度网盘 API 权限还在审批时保持 false —— 后台入口置灰不可用、worker
    # 不跑定时同步、手动拉取/授权/合同导入自动建目录全部禁用；审批通过后改 true 并
    # docker compose up -d 重建容器生效。
    baidu_pan_enabled: bool = False
    baidu_pan_app_key: str = ""
    baidu_pan_secret_key: str = ""
    baidu_pan_redirect_uri: str = "https://zsd-fab.com/api/baidu-pan/oauth/callback"
    # worker 定时拉取网盘新资料的间隔（分钟），默认 60；手动拉取不受此限制
    baidu_pan_sync_interval_minutes: int = 60

    @property
    def database_url(self) -> str:
        return f"mysql+pymysql://{self.db_user}:{self.db_password}@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
