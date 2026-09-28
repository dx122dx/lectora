# 临高启明本地阅读器

基于公开数据源的本地阅读器：**目录树浏览**（多选、懒加载、目录页、wiki 延迟抓取）与 **txt / docx / pdf / epub 导出**。

## 快速开始

```bash
pip install -r requirements.txt

python3 main.py browse                       # 启动 Web 阅读器 → http://127.0.0.1:8000
python3 main.py update                        # 更新全部数据源
python3 main.py update huijiwiki              # 只更新指定源
python3 main.py list 0001
python3 main.py read 0001/0001
python3 main.py export 0001 -f EPUB