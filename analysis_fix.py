from huggingface_hub import list_repo_files
print([f for f in list_repo_files("hao-li/AIDev", repo_type="dataset") if "task" in f.lower()])
