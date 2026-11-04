import json, os, sys

DATA = r"C:\zenith\app\zx_data"
PROFILES = {
    "1": ("profile_主模型_27B_稳定.json", "主模型 27B（稳定·推荐）"),
    "2": ("profile_高速_MoE_35B.json", "高速 MoE 35B-A3B"),
    "3": ("profile_Gemma4_26B_A4B.json", "Gemma4 26B-A4B 无审查（MoE）"),
    "4": ("profile_GPT_OSS_20B_无审查.json", "GPT-OSS 20B 无审查（64K·最快）"),
}
CURRENT = os.path.join(DATA, "client_config.json")
BACKUP = os.path.join(DATA, "client_config.backup_before_optimize.json")


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(p, d):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def show(d):
    print(f"    模型   : {os.path.basename(d['model_file'])}")
    print(f"    gpu_layers(ngl) = {d['gpu_layers']}   ctx_size = {d['ctx_size']}")
    print(f"    extra_args      = {' '.join(d.get('extra_args', []))}")


def main():
    if len(sys.argv) > 1:
        choice = sys.argv[1].strip()
    else:
        print("=" * 62)
        print(" 千问助手 - 模型配置切换")
        print("=" * 62)
        for k, (fn, label) in PROFILES.items():
            print(f"  [{k}] {label}")
            try:
                show(load(os.path.join(DATA, fn)))
            except Exception as e:
                print(f"    (读取失败: {e})")
            print()
        print("  [r] 恢复到优化前的原始配置")
        print("  [s] 只查看当前配置，不改动")
        print("=" * 62)
        choice = input("请输入序号后回车: ").strip().lower()

    if choice in ("", "s"):
        print("\n当前配置:")
        show(load(CURRENT))
        return 0

    if choice == "r":
        if not os.path.exists(BACKUP):
            print("找不到备份文件，无法恢复。")
            return 1
        save(CURRENT, load(BACKUP))
        print("已恢复原始配置（gpu_layers=34）。请重启千问助手。")
        show(load(CURRENT))
        return 0

    if choice not in PROFILES:
        print(f"无效选择: {choice!r}")
        return 1

    fn, label = PROFILES[choice]
    src = os.path.join(DATA, fn)
    if not os.path.exists(src):
        print(f"找不到配置文件: {src}")
        return 1
    prof = load(src)
    model = prof.get("model_file", "")
    if not os.path.exists(model):
        print(f"[警告] 模型文件不存在，仍会写入配置:\n  {model}")

    # safety: keep a backup of whatever is there now before overwriting
    if os.path.exists(CURRENT) and not os.path.exists(BACKUP):
        save(BACKUP, load(CURRENT))

    save(CURRENT, prof)
    print(f"\n已切换到: {label}")
    show(prof)
    print("\n请重启千问助手（退出后重新双击“千问助手”图标）使配置生效。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
