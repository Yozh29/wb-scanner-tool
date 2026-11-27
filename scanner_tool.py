#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import tkinter as tk
from tkinter import ttk, messagebox
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import json
import os
import sys
from datetime import datetime, timedelta
import threading
import time

CONFIG_FILE = "scanner_config.json"
CACHE_FILE = "barcode_cache.json"

DEFAULT_CONFIG = {
    "token": "",
    "delay": 0.1,
    "batch_size": 100,
    "days": 30
}

API_URLS = {
    "supplies": "https://marketplace-api.wildberries.ru/api/v3/supplies",
    "orders": "https://marketplace-api.wildberries.ru/api/v3/orders",
    "add_orders_to_supply": "https://marketplace-api.wildberries.ru/api/marketplace/v3/supplies/{}/orders"
}


class ApiClient:
    def __init__(self, token):
        self.token = token
        self.session = requests.Session()
        retry = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
        self.session.mount("https://", HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20))
        self.delay = 0.05
        self.last_request = 0

    @property
    def headers(self):
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json"
        }

    def _request(self, method, url, **kwargs):
        max_retries = 5
        for attempt in range(max_retries):
            elapsed = time.time() - self.last_request
            if elapsed < self.delay:
                time.sleep(self.delay - elapsed)
            self.last_request = time.time()

            try:
                if method == "GET":
                    response = self.session.get(url, headers=self.headers,
                                                params=kwargs.get("params"), timeout=15)
                elif method == "POST":
                    response = self.session.post(url, headers=self.headers,
                                                 json=kwargs.get("json"),
                                                 params=kwargs.get("params"), timeout=15)
                elif method == "PATCH":
                    response = self.session.patch(url, headers=self.headers,
                                                  json=kwargs.get("json"), timeout=15)
                else:
                    return None

                if response.status_code != 429:
                    return response

                wait_time = (attempt + 1) * 2
                time.sleep(wait_time)
            except requests.exceptions.Timeout:
                if attempt < max_retries - 1:
                    time.sleep(1)
                else:
                    return None
            except Exception:
                if attempt < max_retries - 1:
                    time.sleep(1)
                else:
                    return None
        return None

    def get(self, url, params=None):
        return self._request("GET", url, params=params)

    def post(self, url, json_data=None, params=None):
        return self._request("POST", url, json=json_data, params=params)

    def patch(self, url, json_data=None):
        return self._request("PATCH", url, json=json_data)


class ScannerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Сканер заказов - Перенос в новую поставку")
        self.root.geometry("1100x700")

        if getattr(sys, 'frozen', False):
            self.app_path = os.path.dirname(sys.executable)
        else:
            self.app_path = os.path.dirname(os.path.abspath(__file__))

        self.config_file = os.path.join(self.app_path, CONFIG_FILE)
        self.cache_file = os.path.join(self.app_path, CACHE_FILE)
        self.desktop = os.path.join(os.path.expanduser("~"), "Desktop")

        self.config = self._load_config()
        self.api = ApiClient(self.config.get("token", ""))
        self.barcode_index = self._load_cache()

        self.supplies = []
        self.selected_supply = None
        self.orders_dict = {}
        self.scanned_orders = []
        self.data_loaded = False

        self._create_widgets()

        if self.config.get("token"):
            self.root.after(500, self._auto_load)

    def _load_config(self):
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    return {**DEFAULT_CONFIG, **json.load(f)}
            except Exception:
                pass
        return DEFAULT_CONFIG.copy()

    def _save_config(self):
        try:
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _load_cache(self):
        if os.path.exists(self.cache_file):
            try:
                with open(self.cache_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _save_cache(self):
        try:
            with open(self.cache_file, 'w', encoding='utf-8') as f:
                json.dump(self.barcode_index, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _auto_load(self):
        threading.Thread(target=self._load_supplies, daemon=True).start()

    def _add_log(self, message, error=False):
        if hasattr(self, 'log_text'):
            timestamp = datetime.now().strftime("%H:%M:%S")
            self.log_text.insert("end", f"[{timestamp}] {message}\n")
            self.log_text.see("end")

    def _update_status(self, message):
        if hasattr(self, 'status_var'):
            self.status_var.set(message)

    def _create_widgets(self):
        main_container = tk.Frame(self.root)
        main_container.pack(fill="both", expand=True, padx=10, pady=5)

        settings_frame = tk.LabelFrame(main_container, text="Настройки и выбор поставки",
                                       font=("Arial", 10, "bold"), padx=10, pady=10)
        settings_frame.pack(fill="x", pady=(0, 5))

        token_frame = tk.Frame(settings_frame)
        token_frame.pack(fill="x", pady=5)

        tk.Label(token_frame, text="Токен:", font=("Arial", 9)).pack(side="left", padx=5)
        self.token_var = tk.StringVar(value=self.config.get("token", ""))
        tk.Entry(token_frame, textvariable=self.token_var, width=50, show="*").pack(side="left", fill="x", expand=True, padx=5)

        tk.Button(token_frame, text="💾 Сохранить", command=self._save_token,
                  bg="#4CAF50", fg="white", font=("Arial", 9), padx=10).pack(side="left", padx=2)

        supply_frame = tk.Frame(settings_frame)
        supply_frame.pack(fill="x", pady=10)

        tk.Label(supply_frame, text="Поставка:", font=("Arial", 10)).pack(side="left", padx=5)

        self.supply_combo = ttk.Combobox(supply_frame, width=40, state="readonly")
        self.supply_combo.pack(side="left", fill="x", expand=True, padx=5)
        self.supply_combo.bind("<<ComboboxSelected>>", self._on_supply_selected)

        tk.Button(supply_frame, text="🔄 Обновить", command=self._auto_load,
                  bg="#2196F3", fg="white", font=("Arial", 9), padx=10).pack(side="left", padx=5)

        tk.Button(supply_frame, text="📥 ЗАГРУЗИТЬ ЗАКАЗЫ",
                  command=lambda: threading.Thread(target=self._load_orders, daemon=True).start(),
                  bg="#FF9800", fg="white", font=("Arial", 9, "bold"), padx=15).pack(side="left", padx=5)

        ready_frame = tk.Frame(settings_frame)
        ready_frame.pack(fill="x", pady=5)

        self.ready_canvas = tk.Canvas(ready_frame, width=20, height=20, highlightthickness=0)
        self.ready_canvas.pack(side="left", padx=5)
        self.ready_circle = self.ready_canvas.create_oval(2, 2, 18, 18, fill="red", outline="darkgray")

        self.ready_label = tk.Label(ready_frame, text="❌ Данные не загружены",
                                    font=("Arial", 10, "bold"), fg="red")
        self.ready_label.pack(side="left", padx=5)

        self.supply_info_label = tk.Label(settings_frame, text="", fg="gray", font=("Arial", 9))
        self.supply_info_label.pack(fill="x", pady=5)

        self.progress = ttk.Progressbar(settings_frame, mode="indeterminate", length=400)
        self.progress.pack(fill="x", pady=5)
        self.progress_label = tk.Label(settings_frame, text="", fg="gray", font=("Arial", 8))
        self.progress_label.pack()

        scan_frame = tk.LabelFrame(main_container, text="Сканирование стикеров",
                                   font=("Arial", 11, "bold"), padx=10, pady=10)
        scan_frame.pack(fill="both", expand=True, pady=(0, 5))

        self.scan_entry = tk.Entry(scan_frame, font=("Consolas", 14))
        self.scan_entry.pack(fill="x", pady=5)
        self.scan_entry.bind("<Return>", self._process_scan)
        self.scan_entry.insert(0, "Отсканируйте стикер...")
        self.scan_entry.config(fg="gray")
        self.scan_entry.bind("<FocusIn>", self._on_scan_focus_in)
        self.scan_entry.bind("<FocusOut>", self._on_scan_focus_out)

        info_frame = tk.Frame(scan_frame)
        info_frame.pack(fill="x", pady=5)

        self.order_info_var = tk.StringVar(value="Ожидание сканирования...")
        tk.Label(info_frame, textvariable=self.order_info_var,
                 fg="blue", font=("Arial", 10, "bold")).pack(anchor="w")

        table_frame = tk.Frame(scan_frame)
        table_frame.pack(fill="both", expand=True, pady=5)

        tk.Label(table_frame, text="Заказы для переноса (двойной клик - удалить):",
                 font=("Arial", 9)).pack(anchor="w")

        columns = ("№ заказа", "Стикер", "Артикул")
        self.scanned_tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=5)

        self.scanned_tree.heading("№ заказа", text="№ заказа")
        self.scanned_tree.heading("Стикер", text="Стикер")
        self.scanned_tree.heading("Артикул", text="Артикул")

        self.scanned_tree.column("№ заказа", width=150)
        self.scanned_tree.column("Стикер", width=300)
        self.scanned_tree.column("Артикул", width=250)

        self.scanned_tree.pack(side="left", fill="both", expand=True)
        self.scanned_tree.bind("<Double-Button-1>", self._remove_item)

        scrollbar = ttk.Scrollbar(table_frame, command=self.scanned_tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.scanned_tree.configure(yscrollcommand=scrollbar.set)

        self.counter_label = tk.Label(scan_frame, text="Отсканировано: 0",
                                      font=("Arial", 10, "bold"), fg="green")
        self.counter_label.pack(anchor="w", pady=5)

        self.transfer_btn = tk.Button(
            scan_frame,
            text="📦 ПЕРЕНЕСТИ ЗАКАЗЫ В НОВУЮ ПОСТАВКУ",
            command=lambda: threading.Thread(target=self._transfer_orders, daemon=True).start(),
            state="disabled",
            bg="#4CAF50", fg="white",
            font=("Arial", 13, "bold"),
            padx=20, pady=15,
            cursor="hand2"
        )
        self.transfer_btn.pack(fill="x", pady=10)

        log_frame = tk.LabelFrame(main_container, text="Лог операций",
                                  font=("Arial", 10, "bold"), padx=10, pady=5)
        log_frame.pack(fill="both", expand=True)

        self.log_text = tk.Text(log_frame, height=6, font=("Consolas", 9), wrap="word")
        self.log_text.pack(side="left", fill="both", expand=True)

        log_scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        log_scroll.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=log_scroll.set)

        self.status_var = tk.StringVar(value="Готов к работе")
        tk.Label(self.root, textvariable=self.status_var,
                 relief="sunken", anchor="w", padx=10, font=("Arial", 9)).pack(side="bottom", fill="x")

    def _on_scan_focus_in(self, event):
        if self.scan_entry.get() == "Отсканируйте стикер...":
            self.scan_entry.delete(0, tk.END)
            self.scan_entry.config(fg="black")

    def _on_scan_focus_out(self, event):
        if not self.scan_entry.get():
            self.scan_entry.insert(0, "Отсканируйте стикер...")
            self.scan_entry.config(fg="gray")

    def _set_ready(self, ready, message=""):
        self.data_loaded = ready
        if ready:
            self.ready_canvas.itemconfig(self.ready_circle, fill="#00FF00")
            self.ready_label.config(text=message or "✅ Готово! Можно сканировать", fg="green")
        else:
            self.ready_canvas.itemconfig(self.ready_circle, fill="red")
            self.ready_label.config(text=message or "❌ Данные не загружены", fg="red")

    def _save_token(self):
        token = self.token_var.get().strip()
        if not token:
            messagebox.showerror("Ошибка", "Введите токен!")
            return
        self.config["token"] = token
        self._save_config()
        self._add_log("✅ Токен сохранен")
        self._auto_load()

    def _on_supply_selected(self, event):
        if self.supply_combo.current() >= 0 and self.supplies:
            self.selected_supply = self.supplies[self.supply_combo.current()]
            sname = self.selected_supply.get("name", "")
            sid = self.selected_supply.get("id", "")
            self.supply_info_label.config(text=f"Выбрана: {sname} (ID: {sid})", fg="blue")
            self._set_ready(False, "Выбрана поставка. Нажмите «Загрузить заказы»")

    def _load_supplies(self):
        self._update_status("Загрузка поставок...")
        self.progress.start()

        try:
            all_supplies = []
            next_val = 0
            cutoff = datetime.now() - timedelta(days=self.config.get("days", 30))

            while True:
                r = self.api.get(API_URLS["supplies"], params={"limit": 1000, "next": next_val})
                if not r or r.status_code != 200:
                    break

                for s in r.json().get("supplies", []):
                    if s.get("closed", False):
                        continue
                    try:
                        d = datetime.strptime(s.get("createdAt", "")[:19], "%Y-%m-%dT%H:%M:%S")
                        if d >= cutoff:
                            all_supplies.append(s)
                    except Exception:
                        pass

                next_val = r.json().get("next", 0)
                if next_val == 0:
                    break

            self.supplies = sorted(all_supplies, key=lambda x: x.get("createdAt", ""), reverse=True)

            if self.supplies:
                names = [f"{s.get('id', '')} - {s.get('name', '')}" for s in self.supplies]
                self.supply_combo["values"] = names
                self.supply_combo.current(0)
                self._on_supply_selected(None)
                self._add_log(f"✅ Загружено {len(self.supplies)} активных поставок")
                self._update_status(f"✅ {len(self.supplies)} поставок")
            else:
                self._add_log("⚠️ Активных поставок не найдено")
                self.supply_combo["values"] = []

        except Exception as e:
            self._add_log(f"❌ Ошибка: {str(e)}")
        finally:
            self.progress.stop()

    def _load_orders(self):
        if not self.selected_supply:
            messagebox.showwarning("Предупреждение", "Выберите поставку!")
            return

        supply = self.selected_supply

        self._update_status("Загрузка заказов...")
        self.progress.start()
        self.progress_label.config(text="Поиск заказов...")

        self.orders_dict = {}
        self.scanned_orders = []
        self._update_scanned_list()
        self.transfer_btn.config(state="disabled")
        self._set_ready(False, "Загрузка...")

        threading.Thread(target=self._load_orders_worker, args=(supply,), daemon=True).start()

    def _load_orders_worker(self, supply):
        sid = supply.get("id", "")

        self.orders_dict = {}
        all_order_ids = []

        for days_back in [7, 30]:
            date_from = int((datetime.now() - timedelta(days=days_back)).timestamp())
            next_val = 0

            self._add_log(f"  Поиск за {days_back} дн...")
            self.root.after(0, lambda d=days_back: self.progress_label.config(text=f"Поиск за {d} дн..."))

            while True:
                r = self.api.get(API_URLS["orders"], params={
                    "limit": 1000,
                    "next": next_val,
                    "dateFrom": date_from
                })

                if not r or r.status_code != 200:
                    break

                orders = r.json().get("orders", [])
                if not orders:
                    break

                for o in orders:
                    if str(o.get("supplyId", "")) == sid:
                        oid = str(o.get("id", ""))
                        art = str(o.get("article", o.get("nmId", ""))).strip()

                        self.orders_dict[oid] = {
                            "article": art,
                            "order_id": oid
                        }
                        all_order_ids.append(o.get("id"))

                next_val = r.json().get("next", 0)
                if next_val == 0:
                    break

            if self.orders_dict:
                break

        self._add_log(f"  ✅ Найдено заказов: {len(self.orders_dict)}")
        self.root.after(0, lambda: self.progress_label.config(text=f"Заказов: {len(self.orders_dict)}"))

        if all_order_ids:
            self._load_stickers(all_order_ids)

        total = len(self.orders_dict)
        stickers = len(self.barcode_index)
        self._add_log(f"🎯 ГОТОВО! Заказов: {total}, стикеров: {stickers}")

        self.root.after(0, lambda: self.progress_label.config(text=""))
        self.root.after(0, lambda: self.progress.stop())
        self.root.after(0, lambda: self._update_status(f"✅ {total} заказов, {stickers} стикеров"))
        self.root.after(0, lambda: self._set_ready(True, f"✅ Готово! {total} заказов"))
        self.root.after(0, lambda: self.scan_entry.focus_set())

    def _load_stickers(self, order_ids):
        missing = [oid for oid in order_ids if str(oid) not in self.barcode_index]

        if not missing:
            self._add_log(f"  🏷️ Все стикеры уже в кэше ({len(self.barcode_index)})")
            return

        self._add_log(f"  🏷️ Загрузка стикеров ({len(missing)} новых)...")
        self.root.after(0, lambda: self.progress_label.config(text=f"Стикеры: 0/{len(missing)}"))

        new_count = 0
        stickers_url = "https://marketplace-api.wildberries.ru/api/v3/orders/stickers"

        for i in range(0, len(missing), 100):
            batch = missing[i:i + 100]

            r = self.api.post(stickers_url,
                              json_data={"orders": batch},
                              params={"type": "png", "width": 58, "height": 40})

            if r and r.status_code == 200:
                for s in r.json().get("stickers", []):
                    barcode = str(s.get("barcode", "")).strip()
                    part_a = str(s.get("partA", ""))
                    part_b = str(s.get("partB", ""))

                    if barcode and part_a and part_b:
                        clean_key = barcode.upper().lstrip("*").strip()
                        self.barcode_index[clean_key] = {
                            "orderId": str(s.get("orderId")),
                            "sticker": part_a + part_b
                        }
                        new_count += 1

            progress = min(i + len(batch), len(missing))
            self.root.after(0, lambda p=progress, t=len(missing):
                            self.progress_label.config(text=f"Стикеры: {p}/{t}"))

            if i + 100 < len(missing):
                time.sleep(0.1)

        if new_count > 0:
            self._save_cache()
            self._add_log(f"  ✅ Добавлено: {new_count}")
        else:
            self._add_log(f"  ⚠️ Стикеры не получены")

    def _process_scan(self, event=None):
        if not self.data_loaded:
            messagebox.showwarning("Данные не загружены", "Сначала загрузите заказы!")
            return

        raw = self.scan_entry.get().strip()

        if not raw or raw == "Отсканируйте стикер...":
            return

        self.scan_entry.delete(0, tk.END)

        if not raw.startswith("*"):
            self.order_info_var.set("❌ Стикер должен начинаться с *")
            self.root.after(2000, lambda: self.order_info_var.set("Ожидание сканирования..."))
            return

        clean = raw.upper().lstrip("*").strip()

        info = self.barcode_index.get(clean)

        if not info:
            for key, val in self.barcode_index.items():
                if key.replace("!", "").replace("*", "") == clean.replace("!", "").replace("*", ""):
                    info = val
                    break

        if not info:
            self.order_info_var.set(f"❌ Штрихкод не найден")
            self._add_log(f"  ❌ Не найден: {clean}")
            self.root.after(3000, lambda: self.order_info_var.set("Ожидание сканирования..."))
            return

        order_id = info["orderId"]

        if order_id not in self.orders_dict:
            self.order_info_var.set(f"❌ Заказ {order_id} не в списке загруженных")
            self.root.after(3000, lambda: self.order_info_var.set("Ожидание сканирования..."))
            return

        if order_id in [s["order_id"] for s in self.scanned_orders]:
            self.order_info_var.set(f"⚠️ Заказ {order_id} уже в списке")
            self.root.after(2000, lambda: self.order_info_var.set("Ожидание сканирования..."))
            return

        o = self.orders_dict[order_id]
        self.scanned_orders.append({
            "order_id": order_id,
            "sticker": info["sticker"],
            "article": o["article"]
        })

        self._update_scanned_list()
        self.transfer_btn.config(state="normal")

        self.order_info_var.set(
            f"✅ {order_id} | {o['article']} | Всего: {len(self.scanned_orders)}"
        )
        self.counter_label.config(text=f"Отсканировано: {len(self.scanned_orders)}")

        self._add_log(f"  ✅ {order_id} | {o['article']}")

    def _update_scanned_list(self):
        for item in self.scanned_tree.get_children():
            self.scanned_tree.delete(item)

        for s in self.scanned_orders:
            self.scanned_tree.insert("", "end", values=(
                s["order_id"],
                s["sticker"][:40],
                s["article"]
            ))

        self.counter_label.config(text=f"Отсканировано: {len(self.scanned_orders)}")

    def _remove_item(self, event):
        selection = self.scanned_tree.selection()
        if not selection:
            return

        item = selection[0]
        values = self.scanned_tree.item(item, "values")

        if not values:
            return

        order_id = values[0]

        self.scanned_orders = [s for s in self.scanned_orders if s["order_id"] != str(order_id)]
        self._update_scanned_list()

        if not self.scanned_orders:
            self.transfer_btn.config(state="disabled")

        self._add_log(f"🗑️ Удален: {order_id}")
        self.order_info_var.set(f"Удален заказ {order_id}")
        self.root.after(2000, lambda: self.order_info_var.set("Ожидание сканирования..."))

    def _transfer_orders(self):
        if not self.scanned_orders:
            messagebox.showwarning("Предупреждение", "Нет заказов для переноса!")
            return

        count = len(self.scanned_orders)
        date_str = datetime.now().strftime("%d.%m.%Y")
        supply_name = f"Перенос {date_str}"

        result = messagebox.askyesno(
            "Подтверждение",
            f"Перенести {count} заказов в новую поставку?\n\n"
            f"Поставка: «{supply_name}»\n"
            f"Будет сохранен Excel-отчет\n\n"
            f"Продолжить?"
        )

        if not result:
            return

        self._update_status("Перенос...")
        self.progress.start()
        self.transfer_btn.config(state="disabled")

        try:
            self._add_log(f"📦 Создание поставки: «{supply_name}»")

            r = self.api.post(API_URLS["supplies"], json_data={"name": supply_name})

            if not r:
                self._add_log("❌ Нет ответа от сервера при создании поставки")
                return

            if r.status_code not in [200, 201]:
                self._add_log(f"❌ Ошибка создания поставки: {r.status_code}")
                self._add_log(f"  Ответ: {r.text[:200]}")
                return

            new_supply_id = r.json().get("id")
            self._add_log(f"✅ Поставка создана: {new_supply_id}")

            order_ids = [int(s["order_id"]) for s in self.scanned_orders]
            total = len(order_ids)
            transferred = []
            cancelled = []

            batch_size = self.config["batch_size"]
            url_template = API_URLS["add_orders_to_supply"]

            for i in range(0, total, batch_size):
                batch = order_ids[i:i + batch_size]
                batch_num = i // batch_size + 1
                total_batches = (total + batch_size - 1) // batch_size

                self._update_status(f"Пакет {batch_num}/{total_batches}")
                self._add_log(f"📤 Пакет {batch_num}/{total_batches} ({len(batch)} зак.)")

                url = url_template.format(new_supply_id)
                r = self.api.patch(url, json_data={"orders": batch})

                if r and r.status_code in [200, 204]:
                    transferred.extend(batch)
                    self._add_log(f"  ✅ +{len(batch)}")
                elif r:
                    self._add_log(f"  ⚠️ Статус: {r.status_code}, пробуем по одному...")

                    for oid in batch:
                        r2 = self.api.patch(url, json_data={"orders": [oid]})
                        if r2 and r2.status_code in [200, 204]:
                            transferred.append(oid)
                        else:
                            if r2 and r2.status_code == 400:
                                cancelled.append(oid)
                else:
                    self._add_log(f"  ❌ Нет ответа, пробуем по одному...")
                    for oid in batch:
                        r2 = self.api.patch(url, json_data={"orders": [oid]})
                        if r2 and r2.status_code in [200, 204]:
                            transferred.append(oid)
                            self._add_log(f"    ✅ {oid}")
                        else:
                            status = r2.status_code if r2 else 'нет ответа'
                            self._add_log(f"    ❌ {oid} ({status})")
                            if r2 and r2.status_code == 400:
                                cancelled.append(oid)

                if i + batch_size < total:
                    time.sleep(0.5)

            self._save_report(new_supply_id, transferred, cancelled, supply_name)

            msg = f"📊 Результаты:\n\n✅ Перенесено: {len(transferred)}/{total}\n📦 Поставка: {supply_name}"

            if cancelled:
                msg += f"\n\n⚠️ Отмененные заказы ({len(cancelled)}):\n"
                for oid in cancelled[:10]:
                    scan = next((s for s in self.scanned_orders if s["order_id"] == str(oid)), None)
                    if scan:
                        msg += f"  • {oid} - {scan['article']}\n"

            msg += f"\n📄 Отчет сохранен на рабочем столе"

            messagebox.showinfo("Готово", msg)

            self._add_log(f"✅ Перенесено: {len(transferred)}/{total}")

            if len(transferred) > 0:
                self.scanned_orders = []
                self._update_scanned_list()
                self.transfer_btn.config(state="disabled")
                self.order_info_var.set("Готово. Можно сканировать дальше")
                self.counter_label.config(text="Отсканировано: 0")
                self.root.after(2000, self._auto_load)

        except Exception as e:
            self._add_log(f"❌ Ошибка: {str(e)}")
            messagebox.showerror("Ошибка", str(e))
        finally:
            self.progress.stop()
            self.transfer_btn.config(state="normal")
            self._update_status("Готов")

    def _save_report(self, supply_id, transferred, cancelled, supply_name):
        try:
            data = []
            for s in self.scanned_orders:
                oid = s["order_id"]
                if int(oid) in transferred:
                    status = "✅ Перенесен"
                elif int(oid) in cancelled:
                    status = "❌ Отменен"
                else:
                    status = "⚠️ Не перенесен"

                data.append({
                    "№ заказа": oid,
                    "Стикер": s["sticker"],
                    "Артикул": s["article"],
                    "Статус": status,
                    "Поставка": supply_name,
                    "ID поставки": supply_id,
                    "Дата": datetime.now().strftime("%d.%m.%Y %H:%M:%S")
                })

            df = pd.DataFrame(data)

            date_str = datetime.now().strftime("%d.%m.%Y")
            filename = f"Перенос {date_str}.xlsx"
            filepath = os.path.join(self.desktop, filename)

            if os.path.exists(filepath):
                time_str = datetime.now().strftime("%H.%M.%S")
                filename = f"Перенос {date_str} ({time_str}).xlsx"
                filepath = os.path.join(self.desktop, filename)

            with pd.ExcelWriter(filepath, engine='openpyxl') as w:
                df.to_excel(w, sheet_name="Перенос", index=False)

            self._add_log(f"📄 Отчет: {filename}")

        except Exception as e:
            self._add_log(f"❌ Ошибка отчета: {str(e)}")


def main():
    root = tk.Tk()
    root.update_idletasks()

    w, h = 1100, 700
    x = (root.winfo_screenwidth() // 2) - (w // 2)
    y = (root.winfo_screenheight() // 2) - (h // 2)
    root.geometry(f"{w}x{h}+{x}+{y}")

    ScannerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()