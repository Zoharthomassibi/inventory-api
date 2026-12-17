# Runs on import; keeps deployed app self-seeding without manual steps
import subprocess
subprocess.run(["python", "seed.py"])
