import datetime
import tkinter as tk
from tkinter import ttk

# Biến toàn cục dùng chung cho luồng SendEmail
data_df = None
original_df = None
filters = {}
current_period = None
period = None
tree = None
main_frame = None
frame_buttons = None
send_frame = None
label_file = None
entry_file = None
entry_file_kjs = None
filter_mode_var = None
frame_table = None
frame_status_buttons = None
btn_back = None
month_year_var = None
month_year_value = None
selected_row_details = {}
