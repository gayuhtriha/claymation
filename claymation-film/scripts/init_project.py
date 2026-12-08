# Inisialisasi folder proyek claymation-film dari template skill.
# Pakai: python <skill_dir>/scripts/init_project.py <folder_proyek> [nama_video=film]
import os
import shutil
import sys

if len(sys.argv) < 2:
    print("Pakai: python init_project.py <folder_proyek> [nama_video]")
    sys.exit(1)

dest = os.path.abspath(sys.argv[1])
name = sys.argv[2] if len(sys.argv) > 2 else "film"
skill_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def copy_tree_strip_txt(src_dir, dst_dir):
    for root, _, files_in in os.walk(src_dir):
        rel = os.path.relpath(root, src_dir)
        out_dir = os.path.join(dst_dir, rel) if rel != "." else dst_dir
        os.makedirs(out_dir, exist_ok=True)
        for fn in files_in:
            out_name = fn[:-4] if fn.endswith((".ts.txt", ".tsx.txt")) else fn
            shutil.copy2(os.path.join(root, fn), os.path.join(out_dir, out_name))


for sub in [f"src/videos/{name}", "voice", "audio/out", "scripts", "public/clips", "public/frames", "public/stills", "out"]:
    os.makedirs(os.path.join(dest, sub), exist_ok=True)

copy_tree_strip_txt(os.path.join(skill_dir, "templates", "project"), dest)
copy_tree_strip_txt(os.path.join(skill_dir, "templates", "film"), os.path.join(dest, "src", "videos", name))
copy_tree_strip_txt(os.path.join(skill_dir, "templates", "audio"), os.path.join(dest, "audio"))
copy_tree_strip_txt(os.path.join(skill_dir, "scripts"), os.path.join(dest, "scripts"))

root_tsx = os.path.join(dest, "src", "Root.tsx")
if os.path.exists(root_tsx):
    txt = open(root_tsx, encoding="utf-8").read().replace("./videos/film/", f"./videos/{name}/")
    open(root_tsx, "w", encoding="utf-8").write(txt)

print(f"Proyek claymation siap di: {dest} (video: src/videos/{name}/)")
print("Langkah berikutnya: cd <proyek> && npm install && npx tsc --noEmit")
