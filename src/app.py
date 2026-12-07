"""Flask 视图层：只做参数校验与页面渲染，所有存储访问经由服务层。"""
import math
import threading
from functools import wraps

from flask import (Flask, abort, flash, redirect, render_template, request,
                   session, url_for)

from . import commands, projector, queries
from .commands import (DuplicateTitle, DuplicateVote, NoVote, NotFound,
                       ServiceError, ValidationError)
from .config import Config
from .common import fmt_dt


def create_app() -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    app.jinja_env.filters["dt"] = fmt_dt

    # ------------------------------------------------------------------
    # 通用
    # ------------------------------------------------------------------
    def current_user():
        if "user_id" in session:
            return {"id": session["user_id"], "nickname": session.get("nickname", "")}
        return None

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                flash("请先登录", "error")
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)
        return wrapper

    def flush_projection():
        """Web 演示路径：命令提交后立即驱动一次投影，避免页面读到旧计数。

        生产环境可关闭 AUTO_PROJECTOR 并独立运行 `python -m src.projector`。
        注意：写读模型的仍然是投影器，命令接口本身不直接操作 MongoDB。
        """
        try:
            projector.process_batch(limit=50)
        except Exception:  # noqa: BLE001 投影异常不能影响已提交的命令结果
            app.logger.exception("触发投影失败")

    @app.context_processor
    def inject_globals():
        def page_url(target_page: int) -> str:
            args = request.args.to_dict()
            args["page"] = target_page
            return url_for(request.endpoint, **args)

        return {"current_user": current_user(), "page_url": page_url}

    # ------------------------------------------------------------------
    # 登录 / 登出
    # ------------------------------------------------------------------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            nickname = request.form.get("nickname", "")
            try:
                user = commands.ensure_user(nickname)
            except ValidationError as exc:
                flash(str(exc), "error")
                return render_template("login.html", nickname=nickname)
            session["user_id"] = user["id"]
            session["nickname"] = user["nickname"]
            flash(f"欢迎，{user['nickname']}", "success")
            nxt = request.args.get("next") or request.form.get("next")
            return redirect(nxt if nxt and nxt.startswith("/") else url_for("index"))
        return render_template("login.html", nickname="")

    @app.route("/logout")
    def logout():
        session.clear()
        flash("已退出登录", "success")
        return redirect(url_for("index"))

    # ------------------------------------------------------------------
    # 首页 / 检索
    # ------------------------------------------------------------------
    @app.route("/")
    def index():
        page = max(request.args.get("page", 1, type=int), 1)
        tag = request.args.get("tag") or None
        items, total = queries.list_questions(page=page, page_size=Config.PAGE_SIZE, tag=tag)
        total_pages = max(math.ceil(total / Config.PAGE_SIZE), 1)
        return render_template(
            "index.html", items=items, total=total, page=page,
            total_pages=total_pages, active_tag=tag, tags=queries.tag_ranking(),
            mode="hot",
        )

    @app.route("/search")
    def search():
        keyword = (request.args.get("q") or "").strip()
        page = max(request.args.get("page", 1, type=int), 1)
        items, total = ([], 0)
        if keyword:
            items, total = queries.search_questions(keyword, page=page, page_size=Config.PAGE_SIZE)
        total_pages = max(math.ceil(total / Config.PAGE_SIZE), 1)
        return render_template(
            "index.html", items=items, total=total, page=page,
            total_pages=total_pages, active_tag=None, tags=queries.tag_ranking(),
            mode="search", keyword=keyword,
        )

    # ------------------------------------------------------------------
    # 问题详情 / 全部回答
    # ------------------------------------------------------------------
    @app.route("/question/<int:question_id>")
    def question_detail(question_id: int):
        doc = queries.get_question(question_id)
        if not doc:
            flash("问题不存在，或读模型尚未完成投影", "error")
            return redirect(url_for("index"))
        top_ids = [a["answer_id"] for a in doc.get("top_answers", [])]
        user = current_user()
        vote_states = queries.get_vote_state(
            user["id"] if user else None, "question", [question_id]
        )
        answer_votes = queries.get_vote_state(
            user["id"] if user else None, "answer", top_ids
        )
        return render_template(
            "question_detail.html", q=doc, vote_states=vote_states,
            answer_votes=answer_votes, page_size=Config.PAGE_SIZE,
        )

    @app.route("/question/<int:question_id>/answers")
    def question_answers(question_id: int):
        doc = queries.get_question(question_id)
        if not doc:
            flash("问题不存在", "error")
            return redirect(url_for("index"))
        page = max(request.args.get("page", 1, type=int), 1)
        answers, total = queries.list_answers_from_mysql(question_id, page, Config.PAGE_SIZE)
        total_pages = max(math.ceil(total / Config.PAGE_SIZE), 1)
        user = current_user()
        vote_states = queries.get_vote_state(
            user["id"] if user else None, "answer", [a["id"] for a in answers]
        )
        return render_template(
            "answers.html", q=doc, answers=answers, total=total, page=page,
            total_pages=total_pages, answer_votes=vote_states,
        )

    # ------------------------------------------------------------------
    # 提问 / 回答 / 投票
    # ------------------------------------------------------------------
    @app.route("/ask", methods=["GET", "POST"])
    @login_required
    def ask():
        if request.method == "POST":
            title = request.form.get("title", "")
            content = request.form.get("content", "")
            tags = request.form.get("tags", "")
            try:
                question_id = commands.create_question(
                    session["user_id"], title, content, tags
                )
            except (ValidationError, DuplicateTitle) as exc:
                flash(str(exc), "error")
                return render_template("ask.html", title=title, content=content, tags=tags)
            flush_projection()
            flash("提问成功", "success")
            return redirect(url_for("question_detail", question_id=question_id))
        return render_template("ask.html", title="", content="", tags="")

    @app.route("/question/<int:question_id>/answer", methods=["POST"])
    @login_required
    def answer(question_id: int):
        content = request.form.get("content", "")
        try:
            commands.create_answer(session["user_id"], question_id, content)
        except (ValidationError, NotFound) as exc:
            flash(str(exc), "error")
            return redirect(url_for("question_detail", question_id=question_id))
        flush_projection()
        flash("回答已发布", "success")
        return redirect(url_for("question_detail", question_id=question_id))

    @app.route("/vote", methods=["POST"])
    @login_required
    def vote():
        target_type = request.form.get("target_type", "")
        target_id = request.form.get("target_id", type=int)
        direction = request.form.get("direction", type=int)
        question_id = request.form.get("question_id", type=int)
        try:
            qid = commands.cast_vote(session["user_id"], target_type, target_id, direction)
        except (ValidationError, NotFound, DuplicateVote) as exc:
            flash(str(exc), "error")
            return redirect(request.referrer or url_for("index"))
        flush_projection()
        flash("投票成功", "success")
        return redirect(url_for("question_detail", question_id=qid or question_id))

    @app.route("/unvote", methods=["POST"])
    @login_required
    def unvote():
        target_type = request.form.get("target_type", "")
        target_id = request.form.get("target_id", type=int)
        try:
            qid = commands.cancel_vote(session["user_id"], target_type, target_id)
        except (ValidationError, NotFound, NoVote) as exc:
            flash(str(exc), "error")
            return redirect(request.referrer or url_for("index"))
        flush_projection()
        flash("已取消投票", "success")
        return redirect(url_for("question_detail", question_id=qid))

    # ------------------------------------------------------------------
    # 读模型重建
    # ------------------------------------------------------------------
    @app.route("/admin/rebuild", methods=["POST"])
    @login_required
    def rebuild():
        stats = projector.rebuild()
        flash(
            f"读模型重建完成：{stats['questions']} 个问题、{stats['tags']} 个标签，"
            f"补偿事件 {stats['events_marked']} 条",
            "success",
        )
        return redirect(url_for("index"))

    @app.route("/health")
    def health():
        return {
            "mysql": True,
            "mongo": queries.ping_mongo(),
        }

    # ------------------------------------------------------------------
    # 启动可选的后台投影线程（演示模式）
    # ------------------------------------------------------------------
    if Config.AUTO_PROJECTOR and not app.config.get("TESTING"):
        def _worker():
            projector.run_forever(poll_seconds=Config.PROJECTOR_POLL_SECONDS)

        threading.Thread(target=_worker, name="projector", daemon=True).start()

    return app
