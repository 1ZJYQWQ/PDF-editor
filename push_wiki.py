import argparse
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "wiki")
WORK = os.path.join(tempfile.gettempdir(), "pdfeditor-wiki")

def run(args, cwd=None, check=True):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit("命令失败：%s\n%s" % (
            " ".join(args), (r.stderr or r.stdout).strip()))
    return r

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="1ZJYQWQ/PDF-editor",
                    metavar="OWNER/NAME", help="要推 wiki 的仓库")
    ap.add_argument("--dry-run", action="store_true",
                    help="只对比，不写不推")
    args = ap.parse_args()

    if not os.path.isdir(SRC):
        raise SystemExit("没有 wiki 目录：%s" % SRC)
    pages = [n for n in sorted(os.listdir(SRC))
             if n.lower().endswith(".md") and os.path.isfile(os.path.join(SRC, n))]
    if not pages:
        raise SystemExit("wiki 目录里没有 .md 文件")
    print("源目录 %d 个页面：%s" % (len(pages), "、".join(pages)))

    url = "https://github.com/%s.wiki.git" % args.repo
    if os.path.isdir(os.path.join(WORK, ".git")):
        run(["git", "fetch", "origin", "master"], cwd=WORK)
        run(["git", "reset", "--hard", "origin/master"], cwd=WORK)
    else:
        if os.path.isdir(WORK):
            shutil.rmtree(WORK)
        r = subprocess.run(["git", "clone", "--depth", "1", url, WORK],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(
                "clone 失败。Wiki 仓库必须先有一页首页才能 clone：\n"
                "  1. 打开 https://github.com/%s/wiki\n"
                "  2. 点「Create the first page」，随便写一个字，保存\n"
                "  3. 重跑这个脚本\n\n原始错误：\n%s"
                % (args.repo, (r.stderr or r.stdout).strip()))

    changed = []
    for n in pages:
        sp = os.path.join(SRC, n)
        dp = os.path.join(WORK, n)
        with open(sp, "rb") as fp:
            new = fp.read()
        if os.path.isfile(dp):
            with open(dp, "rb") as fp:
                if fp.read() == new:
                    continue
        changed.append(n)
        if args.dry_run:
            continue
        with open(dp, "wb") as fp:
            fp.write(new)

    if not changed:
        print("wiki 已是最新，没有要推的页面")
        return 0
    print("%s%d 个页面：%s" % ("将更新 " if args.dry_run else "",
                              len(changed), "、".join(changed)))
    if args.dry_run:
        return 0

    run(["git", "add", "-A"], cwd=WORK)
    run(["git", "commit", "-m", "文档更新：%s" % "、".join(
        n[:-3] for n in changed)[:120]], cwd=WORK)
    r = run(["git", "push", "origin", "HEAD:master"], cwd=WORK, check=False)
    if r.returncode != 0:
        raise SystemExit("push 失败（多半是没登录 GitHub）：\n%s"
                         % (r.stderr or r.stdout).strip())
    print("已推送 → https://github.com/%s/wiki" % args.repo)
    return 0

if __name__ == "__main__":
    sys.exit(main())
