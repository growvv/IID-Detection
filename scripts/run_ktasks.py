import subprocess
import sys
import os

def run_commands():
    # We use sys.executable to ensure we use the specific python interpreter 
    # that is running this script (handles venv automatically if active)
    python_exe = sys.executable

    # Command 1: Monkey Mode
    cmd1 = [
        python_exe, "scripts/batch_harmony_app_tester_KTask.py",
        "--mode", "monkey",
        "--apps-scope", "important",
        "--tasks-per-app", "10",
        "--max-steps", "100",
        "--delays", "2",
        "--shuffle-tasks",
        "--clear-before-task",
        "--clear-between-apps"
        # "--dry-run"  # This flag indicates no actual actions will be performed
    ]

    # Command 2: Explore Mode
    cmd2 = [
        python_exe, "scripts/batch_harmony_app_tester_KTask.py",
        "--mode", "explore",
        "--apps-scope", "important",
        "--tasks-per-app", "10",
        "--max-steps", "20",
        "--delays", "2",
        "--shuffle-tasks",
        "--clear-before-task",
        "--clear-between-apps"
        # "--dry-run"  # This flag indicates no actual actions will be performed
    ]

    # Command 3: Task Mode
    cmd3 = [
        python_exe, "scripts/batch_harmony_app_tester_KTask.py",
        "--mode", "task",
        "--apps-scope", "important",
        "--apps", "com.tencent.wechat", "com.jd.hm.mall", "com.ss.hm.article.news",
        "--tasks-per-app", "50",
        "--max-steps", "30",
        "--task-select", "stratified",
        "--seed", "123",
        "--delays", "2",
        "--shuffle-tasks",
        # "--dry-run",
        "--clear-before-task",
        "--clear-between-apps"
        # "--dry-run"  # This flag indicates no actual actions will be performed
    ]

    try:
        print("========== STARTING TASK 1: MONKEY MODE ==========")
        # check=True ensures that if the first command fails, the script stops and throws an error
        # subprocess.run(cmd1, check=True)
        
        print("\n========== TASK 1 FINISHED. STARTING TASK 2: EXPLORE MODE ==========")
        # subprocess.run(cmd2, check=True)

        print("\n========== TASK 2 FINISHED. STARTING TASK 3: TASK MODE ==========")
        subprocess.run(cmd3, check=True)
        
        print("\n========== ALL TASKS COMPLETED SUCCESSFULLY ==========")

    except subprocess.CalledProcessError as e:
        print(f"\n[Error] A command failed with exit code {e.returncode}.")
        print("Stopping execution.")
    except KeyboardInterrupt:
        print("\n[Aborted] Script stopped by user.")
    except FileNotFoundError:
        print("\n[Error] Could not find the script file. Make sure you are running this from the correct folder.")

if __name__ == "__main__":
    run_commands()
