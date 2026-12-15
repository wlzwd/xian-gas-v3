"""西安秦华天然气集成 - 常量定义"""

DOMAIN = "xian_gas"

# 秦华燃气 API 端点
API_ORIGIN = "http://wkf.qhgas.com"
API_AUTH = f"{API_ORIGIN}/rs/auth"
API_BASE_URL = f"{API_ORIGIN}/rs/WX"
API_USER_CARD = f"{API_BASE_URL}/userCard"
API_METER_READ = f"{API_BASE_URL}/meterRead"
API_FULSE_ANALYSIS = f"{API_BASE_URL}/getFulseAnalysis"
API_SEARCH_SELLGAS = f"{API_BASE_URL}/searchSellgas"
API_LAST_BALANCE = f"{API_BASE_URL}/getLastBalance"

# 存储
STORAGE_DIR = ".storage/xian_gas"
STORAGE_FILE_GAS_USAGE = "gas_usage"       # 不含扩展名，后面加卡号
STORAGE_FILE_GAS_CONSUMPTION = "gas_consumption"  # 同上

# 配置键
CONF_OPENID = "openid"
CONF_CARD_ID = "card_id"
CONF_USER_NAME = "user_name"
CONF_USER_ID = "user_id"
CONF_TOKEN_S_METER_READ = "token_s_meter_read"
CONF_TOKEN_S_FULSE_BENYUE = "token_s_fulse_benyue"
CONF_TOKEN_S_FULSE_SHANGYUE = "token_s_fulse_shangyue"
CONF_TOKEN_S_SEARCH_SELLGAS = "token_s_search_sellgas"
CONF_REFRESH_HOUR = "refresh_hour"
CONF_REFRESH_MINUTE = "refresh_minute"
CONF_ALLOCATION_DEVICES = "allocation_devices"

# 默认值
DEFAULT_REFRESH_HOUR = 18
DEFAULT_REFRESH_MINUTE = 30

# 传感器（基础传感器始终存在，分配设备传感器动态创建）
SENSOR_GAS_BALANCE = "gas_balance"           # 余额
SENSOR_GAS_DATA = "gas_data"                 # 数据（基础+日数据）
SENSOR_GAS_JIAOFEI = "gas_jiaofei"           # 缴费记录（状态为总额）
SENSOR_GAS_PRICE = "gas_price"               # 单价
SENSOR_GAS_TOTAL = "gas_total"               # 合计用量（累计）
SENSOR_GAS_BENYUE = "gas_benyue"             # 本月用量
SENSOR_GAS_SHANGYUE = "gas_shangyue"         # 上月用量
SENSOR_GAS_TODAY_USAGE = "gas_today_usage"   # 今日用气量
SENSOR_GAS_BATTERY = "gas_battery"           # 燃气表电量（电压）
SENSOR_GAS_SIGNAL = "gas_signal"             # 燃气表信号
SENSOR_GAS_VALVE = "gas_valve"               # 燃气表阀门状态

# 按钮
BUTTON_REFRESH = "refresh"

# 设备名称
DEVICE_NAME = "西安秦华天然气"
