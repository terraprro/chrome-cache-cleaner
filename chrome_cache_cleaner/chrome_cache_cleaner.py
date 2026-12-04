import os, sys, time, ctypes, shutil, tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime, date

SCHEDULE={"08:00","16:00","02:00"}
IDLE_LIMIT=300
LOG=os.path.join(os.environ.get("LOCALAPPDATA",os.path.expanduser("~")),"ChromeCacheCleaner.log")

def idle_seconds():
    class INFO(ctypes.Structure):
        _fields_=[("cbSize",ctypes.c_uint),("dwTime",ctypes.c_uint)]
    x=INFO(); x.cbSize=ctypes.sizeof(INFO)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(x)): return 0
    return max(0,(ctypes.windll.kernel32.GetTickCount()-x.dwTime)/1000)

def cache_dirs():
    root=os.path.join(os.environ.get("LOCALAPPDATA",""),"Google","Chrome","User Data")
    if not os.path.isdir(root): return []
    profiles=[root]+[os.path.join(root,n) for n in os.listdir(root) if n=="Default" or n.startswith("Profile ")]
    return [os.path.join(p,d) for p in profiles for d in ("Cache","Code Cache","GPUCache") if os.path.isdir(os.path.join(p,d))]

def clean():
    removed=skipped=0
    dirs=cache_dirs()
    if not dirs: return 0,0
    for folder in dirs:
        try: names=os.listdir(folder)
        except OSError: skipped+=1; continue
        for n in names:
            p=os.path.join(folder,n)
            try:
                if os.path.islink(p) or os.path.isfile(p): os.remove(p)
                elif os.path.isdir(p): shutil.rmtree(p)
                removed+=1
            except OSError: skipped+=1
    return removed,skipped

class App:
    def __init__(self,r):
        self.r=r; r.title("Chrome Cache Cleaner"); r.geometry("440x290"); r.resizable(False,False)
        r.protocol("WM_DELETE_WINDOW",r.withdraw)
        self.pending=False; self.done=set(); self.day=date.today()
        ttk.Label(r,text="Chrome Cache Cleaner",font=("Segoe UI",16,"bold")).pack(pady=14)
        ttk.Label(r,text="Очищает только Cache, Code Cache и GPUCache Chrome").pack()
        self.status=tk.StringVar(value="Ожидание расписания")
        ttk.Label(r,textvariable=self.status,wraplength=400).pack(pady=14)
        ttk.Label(r,text="Расписание: 08:00 · 16:00 · 02:00").pack()
        ttk.Label(r,text="Автоочистка после 5 минут бездействия Windows").pack(pady=5)
        self.btn=ttk.Button(r,text="Очистить сейчас",command=lambda:self.run(True))
        self.btn.pack(pady=12,ipadx=20,ipady=5)
        ttk.Button(r,text="Открыть журнал",command=lambda:os.startfile(LOG) if os.path.exists(LOG) else None).pack()
        self.log("Программа запущена"); self.tick()
    def log(self,s):
        try:
            with open(LOG,"a",encoding="utf-8") as f:f.write(f"{datetime.now():%F %T} {s}\\n")
        except OSError: pass
    def show(self):
        self.r.deiconify(); self.r.lift(); self.r.attributes("-topmost",True)
        self.r.after(1200,lambda:self.r.attributes("-topmost",False))
    def request(self,t):
        self.pending=True; self.status.set(f"Плановая очистка {t}. Ожидание 5 минут бездействия.")
        self.log("Ожидает очистки "+t); self.show()
    def run(self,manual=False):
        self.status.set("Очистка выполняется…"); self.r.update_idletasks()
        a,b=clean(); self.pending=False
        msg=f"Готово. Удалено элементов: {a}; пропущено/ошибок: {b}."
        self.status.set(msg); self.log(msg)
        if manual: messagebox.showinfo("Chrome Cache Cleaner",msg)
    def tick(self):
        now=datetime.now()
        if now.date()!=self.day:self.done.clear(); self.day=now.date()
        hm=now.strftime("%H:%M")
        if hm in SCHEDULE and hm not in self.done and not self.pending:
            self.done.add(hm); self.request(hm)
        if self.pending:
            idle=idle_seconds()
            if idle>=IDLE_LIMIT:self.run()
            else:self.status.set(f"Ожидает очистки · бездействие Windows: {int(idle)} сек. · осталось {int(IDLE_LIMIT-idle)} сек.")
        self.r.after(5000,self.tick)

if __name__=="__main__":
    if os.name!="nt": raise SystemExit("Windows only")
    root=tk.Tk(); App(root); root.mainloop()
