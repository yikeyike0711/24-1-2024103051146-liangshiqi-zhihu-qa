"""启动 Flask 应用：python run.py"""
from src.app import create_app

app = create_app()

if __name__ == "__main__":
    # 关闭 debug reloader，避免投影线程被重复启动
    app.run(host="127.0.0.1", port=5000, debug=False)
