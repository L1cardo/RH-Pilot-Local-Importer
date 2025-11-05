import logging
import re
import os
from eventmanager import Evt
from data_import import DataImporter
from data_export import DataExporter
from Database import ProgramMethod
from io import BytesIO
from openpyxl import load_workbook
from collections import defaultdict

# 优化：预定义颜色映射字典，提升查找速度
COLOR_MAP = {
    "Blue": "#0022ff", "蓝": "#0022ff",
    "Orange": "#ff5500", "橙": "#ff5500",
    "Green": "#00ff22", "绿": "#00ff22",
    "Red": "#ff0055", "红": "#ff0055",
    "Yellow": "#ddff00", "黄": "#ddff00",
    "Purple": "#7700ff", "紫": "#7700ff",
    "Cyan": "#00ffdd", "青": "#00ffdd",
    "Grey": "#aaaaaa", "灰": "#aaaaaa"
}

logger = logging.getLogger(__name__)


def import_pilots(importer_class, rhapi, data, args):
    if not data:
        return False

    try:
        excel_file = BytesIO(data)
        workbook = load_workbook(filename=excel_file)
        sheet = workbook.active
    except Exception as ex:
        logger.error("Unable to import file: {}".format(str(ex)))
        return False

    heats = defaultdict(list)

    # 优化：创建查找表，避免重复数据库查询
    pilot_lookup = {(p.name, p.callsign): p for p in rhapi.db.pilots}

    logger.info("Importing Pilots...")
    for index, row in enumerate(sheet.iter_rows(values_only=True)):
        # 安全检查：确保行不为空且至少有6列
        if not row or len(row) < 6:
            logger.warning(f"Row {index} is incomplete or malformed, skipping")
            continue

        if index == 0:
            # 安全检查：确保class_name不为空
            if not row[0]:
                logger.error("Class name cannot be empty in row 0")
                return False
            class_name = row[0]
        elif index != 1:
            pilot_heat = row[0]
            pilot_name = row[1]
            pilot_callsign = row[2]
            pilot_team = row[3]
            pilot_frequency = row[4]
            pilot_color = get_pilot_color(row[5])

            if pilot_heat and pilot_name and pilot_callsign:
                # 安全检查：验证数据类型
                if isinstance(pilot_heat, (int, float, str)) and isinstance(pilot_name, str) and isinstance(pilot_callsign, str):
                    pilot = {
                        "heat": int(pilot_heat) if isinstance(pilot_heat, (int, float)) else str(pilot_heat),
                        "name": str(pilot_name).strip(),
                        "callsign": str(pilot_callsign).strip(),
                        "team": str(pilot_team).strip() if pilot_team else "",
                        "frequency": str(pilot_frequency).strip() if pilot_frequency else "",
                        "color": pilot_color,
                    }
                else:
                    logger.warning(f"Invalid data types in row {index}, skipping")
                    continue

                # 优化：使用查找表快速检查飞行员是否存在
                pilot_key = (pilot["name"], pilot["callsign"])
                existing_pilot = pilot_lookup.get(pilot_key)

                if not existing_pilot:
                    rhapi.db.pilot_add(
                        name=pilot["name"],
                        callsign=pilot["callsign"],
                        team=pilot["team"],
                        color=pilot["color"],
                    )
                    logger.info(f"Pilot added: {pilot}")
                else:
                    logger.info(f"Pilot alredy exists: {pilot}")

                pilot_id = get_pilot_id(rhapi, pilot)
                heats[pilot_heat].append(pilot_id)

    # rhapi.ui.broadcast_pilots()
    logger.info("Import Pilots complete")

    # 安全检查：确保class_name有效
    if not class_name:
        logger.error("No valid class name found in Excel file")
        return False

    # Generate heats
    import_heats(rhapi, class_name, heats)

    return True


def import_heats(rhapi, class_name, heats):
    # 优化：创建比赛级别查找表，避免重复查询
    class_lookup = {rc.name: rc for rc in rhapi.db.raceclasses}
    existing_class = class_lookup.get(class_name)

    if not existing_class:
        race_class = rhapi.db.raceclass_add(name=class_name)
        logger.info(f"Added Race Class: {class_name}")

        logger.info("Importing Heats...")
        # Create heats and associate them with the race class and format
        for heat_name, pilot_ids in heats.items():
            new_heat = rhapi.db.heat_add(name=heat_name)

            # Associate the heat with the race class and format
            rhapi.db.heat_alter(new_heat.id, raceclass=race_class.id)
            # Get all slots for this heat
            slots = rhapi.db.slots_by_heat(new_heat.id)

            # 安全检查：确保slots不为空
            if not slots:
                logger.error(f"No slots available for heat {heat_name}")
                continue

            for index, pilot_id in enumerate(pilot_ids):
                # 安全检查：防止索引越界
                if index >= len(slots):
                    logger.warning(f"Not enough slots in heat {heat_name} for pilot {pilot_id}")
                    break

                slot_id = slots[index].id
                rhapi.db.slot_alter(
                    slot_id, method=ProgramMethod.ASSIGN, pilot=pilot_id
                )

        rhapi.ui.message_notify(
            rhapi.__("Race Class, Pilots and Heats imported successfully")
        )
        logger.info("Race Class, Pilots and Heats imported successfully")

        # rhapi.ui.broadcast_raceclasses()
        # rhapi.ui.broadcast_heats()

    else:
        rhapi.ui.message_alert(
            rhapi.__("Race Class name exists, please change to another name")
        )
        logger.warning("Race Class name exists, please change to another name")


def check_existing_pilot(rhapi, pilot):
    existing_pilots = rhapi.db.pilots
    existing = False
    for existing_pilot in existing_pilots:
        if (
            existing_pilot.name == pilot["name"]
            and existing_pilot.callsign == pilot["callsign"]
        ):
            existing = True
    return existing


def check_existing_class(rhapi, class_name):
    existing_classes = rhapi.db.raceclasses
    existing = False
    for existing_class in existing_classes:
        if existing_class.name == class_name:
            existing = True
    return existing


def get_pilot_id(rhapi, pilot):
    db_pilots = rhapi.db.pilots
    for db_pilot in db_pilots:
        if db_pilot.name == pilot["name"] and db_pilot.callsign == pilot["callsign"]:
            return db_pilot.id
    return None


def get_pilot_color(color):
    # 优化：如果是十六进制颜色，直接返回
    if is_hex_color(color):
        return color

    # 优化：使用字典查找，比多个if-elif更快
    return COLOR_MAP.get(color, "#FFFFFF")  # 默认白色


def is_hex_color(color):
    if color is None or not isinstance(color, str):
        return False
    if color.startswith("#"):
        color = color[1:]
        if len(color) not in (6, 8):
            return False
    elif color.startswith("0x"):
        color = color[2:]
        if len(color) not in (6, 8):
            return False
    else:
        if len(color) not in (6, 8):
            return False
    hex_pattern = r"^[0-9A-Fa-f]+$"
    return bool(re.match(hex_pattern, color))


def assemble_template_en(rhapi):
    template_path = os.path.join(os.path.dirname(__file__), "template", "template.xlsx")
    return template_path


def assemble_template_cn(rhapi):
    template_path = os.path.join(os.path.dirname(__file__), "template", "模板.xlsx")
    return template_path


def write_template_file_en(template_path):
    try:
        with open(template_path, "rb") as f:
            file_data = f.read()
        logger.info("Exporting template file for [Import Pilots and Heats]")
        return {
            "data": file_data,
            "ext": "xlsx",
            "filename": "template.xlsx",
            "encoding": "binary",
        }
    except Exception as e:
        logger.error("Error reading template file: {}".format(str(e)))
        return None


def write_template_file_cn(template_path):
    try:
        with open(template_path, "rb") as f:
            file_data = f.read()
        logger.info("正在导出 [导入飞手及分组-Licardo] 的模板文件")
        return {
            "data": file_data,
            "ext": "xlsx",
            "filename": "模板.xlsx",
            "encoding": "binary",
        }
    except Exception as e:
        logger.error("Error reading template file: {}".format(str(e)))
        return None


def register_importer_handlers(args):
    for importer in [
        DataImporter("Import Pilots and Heats", import_pilots),
        DataImporter("导入飞手及分组-Licardo", import_pilots),
    ]:
        args["register_fn"](importer)


def register_exporter_handlers(args):
    for exporter in [
        DataExporter(
            "Template-Import Pilots and Heats",
            write_template_file_en,
            assemble_template_en,
        ),
        DataExporter(
            "模板-导入飞手及分组-Licardo",
            write_template_file_cn,
            assemble_template_cn,
        ),
    ]:
        args["register_fn"](exporter)


def initialize(rhapi):
    rhapi.events.on(Evt.DATA_IMPORT_INITIALIZE, register_importer_handlers)
    rhapi.events.on(Evt.DATA_EXPORT_INITIALIZE, register_exporter_handlers)
