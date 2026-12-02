"""阻止依赖在测试收集期间将本地部署配置注入进程环境。"""

import os

# pymilvus 导入时调用 load_dotenv；Settings 的显式 dotenv_values 读取不受影响。
# 必须在收集测试模块前设置，fixture 执行时依赖已经导入。
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
