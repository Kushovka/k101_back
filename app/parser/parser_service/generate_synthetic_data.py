"""
Генератор синтетических обучающих данных для дообучения ML-модели
"""

import os
import random
import pandas as pd
from faker import Faker

# Инициализация Faker для русских и английских имен
fake_ru = Faker('ru_RU')
fake_en = Faker('en_US')

# Варианты названий колонок (основано на реальных данных)
COLUMN_VARIANTS = {
    "first_name": [
        "Имя", "имя", "ИМЯ", "name", "Name", "first_name", "First Name",
        "firstName", "Имечко", "given_name"
    ],
    "last_name": [
        "Фамилия", "фамилия", "ФАМИЛИЯ", "surname", "Surname", "last_name",
        "Last Name", "lastName", "Фам", "family_name"
    ],
    "middle_name": [
        "Отчество", "отчество", "ОТЧЕСТВО", "middle_name", "Middle Name",
        "middleName", "patronymic", "Отч"
    ],
    "full_name": [
        "ФИО", "фио", "Ф.И.О", "Ф.И.О.", "fullname", "full_name",
        "Full Name", "Полное имя", "Полное_имя"
    ],
    "email": [
        "email", "Email", "E-mail", "e-mail", "EMAIL", "почта", "Почта",
        "Электронная почта", "mail", "Mail", "мейл", "e_mail", "емейл"
    ],
    "phone": [
        "Телефон", "телефон", "тел", "Тел", "phone", "Phone", "telephone",
        "Мобильный телефон", "моб", "номер телефона", "тел.", "Сотовый",
        "phone_number", "Телефон 1", "Телефон1"
    ],
    "age": [
        "Возраст", "возраст", "age", "Age", "лет", "years", "года"
    ],
    "gender": [
        "Пол", "пол", "ПОЛ", "gender", "Gender", "sex", "Sex", "м/ж"
    ],
    "city": [
        "Город", "город", "city", "City", "Населенный пункт", "location",
        "Место жительства", "гор"
    ],
    "region": [
        "Регион", "регион", "region", "Region", "Область", "область",
        "state", "State", "район"
    ],
    "country": [
        "Страна", "страна", "country", "Country"
    ],
    "address": [
        "Адрес", "адрес", "address", "Address", "Улица", "street",
        "Место проживания", "Адрес проживания", "address_street"
    ],
    "position": [
        "Должность", "должность", "position", "Position", "job", "Job Title",
        "Работа", "Профессия", "occupation", "Позиция"
    ],
    "company": [
        "Компания", "компания", "company", "Company", "Организация",
        "Organization", "Работодатель", "employer", "Место работы", "Компания работодатель"
    ],
    "date": [
        "Дата", "дата", "date", "Date", "Дата рождения", "birthday",
        "birth_date", "Дата создания", "created", "Дата обновления"
    ],
    "comment": [
        "Комментарий", "комментарий", "comment", "Comment", "Примечание",
        "note", "Заметка", "Описание", "description"
    ],
    "id": [
        "id", "ID", "Id", "Идентификатор", "номер", "number", "№", "user_id", "uid"
    ],
    "salary": [
        "Зарплата", "зарплата", "salary", "Salary", "Оплата", "wage", "ЗП"
    ],
    "experience": [
        "Опыт работы", "опыт", "experience", "Experience", "Стаж"
    ],
    "education": [
        "Образование", "образование", "education", "Education"
    ]
}

# Генераторы данных
def generate_first_names(n, lang="mixed"):
    if lang == "ru":
        return [fake_ru.first_name() for _ in range(n)]
    elif lang == "en":
        return [fake_en.first_name() for _ in range(n)]
    else:  # mixed
        return [fake_ru.first_name() if random.random() < 0.7 else fake_en.first_name() for _ in range(n)]

def generate_last_names(n, lang="mixed"):
    if lang == "ru":
        return [fake_ru.last_name() for _ in range(n)]
    elif lang == "en":
        return [fake_en.last_name() for _ in range(n)]
    else:
        return [fake_ru.last_name() if random.random() < 0.7 else fake_en.last_name() for _ in range(n)]

def generate_middle_names(n):
    patronymics = [
        "Иванович", "Петрович", "Сергеевич", "Александрович", "Дмитриевич",
        "Михайлович", "Андреевич", "Алексеевич", "Николаевич", "Владимирович",
        "Ивановна", "Петровна", "Сергеевна", "Александровна", "Дмитриевна",
        "Михайловна", "Андреевна", "Алексеевна", "Николаевна", "Владимировна"
    ]
    return [random.choice(patronymics) if random.random() > 0.2 else "" for _ in range(n)]

def generate_full_names(n, lang="mixed"):
    first = generate_first_names(n, lang)
    last = generate_last_names(n, lang)
    middle = generate_middle_names(n)
    return [f"{l} {f} {m}".strip() for l, f, m in zip(last, first, middle)]

def generate_emails(n):
    domains = ["mail.ru", "gmail.com", "yandex.ru", "yahoo.com", "hotmail.com", "rambler.ru"]
    return [fake_ru.email().replace("@example", f"@{random.choice(domains)}") for _ in range(n)]

def generate_phones(n):
    formats = [
        lambda: f"+7{random.randint(900, 999)}{random.randint(1000000, 9999999)}",
        lambda: f"+7 ({random.randint(900, 999)}) {random.randint(100, 999)}-{random.randint(10, 99)}-{random.randint(10, 99)}",
        lambda: f"8{random.randint(900, 999)}{random.randint(1000000, 9999999)}",
        lambda: f"+1{random.randint(200, 999)}{random.randint(1000000, 9999999)}",
        lambda: f"+380{random.randint(10, 99)}{random.randint(1000000, 9999999)}"
    ]
    return [random.choice(formats)() for _ in range(n)]

def generate_ages(n):
    return [random.randint(18, 70) for _ in range(n)]

def generate_genders(n):
    options = [
        ["мужской", "женский"], ["м", "ж"], ["male", "female"],
        ["M", "F"], ["муж", "жен"], ["Мужской", "Женский"]
    ]
    choice = random.choice(options)
    return [random.choice(choice) for _ in range(n)]

def generate_cities(n, lang="ru"):
    if lang == "ru":
        return [fake_ru.city() for _ in range(n)]
    else:
        cities = ["Москва", "Санкт-Петербург", "Новосибирск", "Екатеринбург", "Казань"]
        return [random.choice(cities) for _ in range(n)]

def generate_regions(n):
    regions = [
        "Московская область", "Ленинградская область", "Свердловская область",
        "Нижегородская область", "Ростовская область", "Краснодарский край"
    ]
    return [random.choice(regions) for _ in range(n)]

def generate_countries(n):
    countries = ["Россия", "США", "Германия", "Франция", "Великобритания", "Канада"]
    return [random.choice(countries) for _ in range(n)]

def generate_addresses(n):
    return [fake_ru.street_address() for _ in range(n)]

def generate_positions(n):
    positions = [
        "Менеджер", "Директор", "Бухгалтер", "Программист", "Аналитик",
        "Консультант", "Специалист", "Инженер", "Дизайнер", "Маркетолог"
    ]
    return [random.choice(positions) for _ in range(n)]

def generate_companies(n):
    return [fake_ru.company() for _ in range(n)]

def generate_dates(n):
    return [fake_ru.date_of_birth(minimum_age=18, maximum_age=70).strftime("%d.%m.%Y") for _ in range(n)]

def generate_comments(n):
    comments = ["Хороший специалист", "Опытный", "Новичок", "Рекомендован", "", ""]
    return [random.choice(comments) for _ in range(n)]

def generate_ids(n):
    return list(range(1, n + 1))

def generate_salaries(n):
    return [random.randint(30000, 150000) for _ in range(n)]

def generate_experience(n):
    exp_options = [
        "1-3 года", "3-5 лет", "5-10 лет", "более 10 лет", "без опыта", "1 год", "2 года"
    ]
    return [random.choice(exp_options) for _ in range(n)]

def generate_education(n):
    edu_options = [
        "Высшее", "Среднее специальное", "Неоконченное высшее",
        "Бакалавр", "Магистр", "Кандидат наук"
    ]
    return [random.choice(edu_options) for _ in range(n)]

# Маппинг типов к генераторам
DATA_GENERATORS = {
    "first_name": lambda n: generate_first_names(n),
    "last_name": lambda n: generate_last_names(n),
    "middle_name": lambda n: generate_middle_names(n),
    "full_name": lambda n: generate_full_names(n),
    "email": generate_emails,
    "phone": generate_phones,
    "age": generate_ages,
    "gender": generate_genders,
    "city": lambda n: generate_cities(n),
    "region": generate_regions,
    "country": generate_countries,
    "address": generate_addresses,
    "position": generate_positions,
    "company": generate_companies,
    "date": generate_dates,
    "comment": generate_comments,
    "id": generate_ids,
    "salary": generate_salaries,
    "experience": generate_experience,
    "education": generate_education
}

def generate_file(output_path, column_types, num_rows=100, file_format="csv"):
    """Генерирует один файл с заданными колонками"""

    # Выбираем случайные названия колонок
    columns = {}
    for col_type in column_types:
        if col_type in COLUMN_VARIANTS:
            col_name = random.choice(COLUMN_VARIANTS[col_type])
            columns[col_name] = col_type

    # Генерируем данные
    data = {}
    for col_name, col_type in columns.items():
        if col_type in DATA_GENERATORS:
            data[col_name] = DATA_GENERATORS[col_type](num_rows)
        else:
            data[col_name] = [f"value_{i}" for i in range(num_rows)]

    # Создаем DataFrame
    df = pd.DataFrame(data)

    # Сохраняем
    if file_format == "csv":
        sep = random.choice([',', ';'])
        df.to_csv(output_path, index=False, sep=sep, encoding='utf-8-sig')
    else:
        df.to_excel(output_path, index=False, engine='openpyxl')

    print(f"Created: {os.path.basename(output_path)} ({len(columns)} cols, {num_rows} rows)")

def generate_dataset(num_files=40, output_dir="train_data"):
    """Генерирует набор синтетических файлов"""

    # Создаем директорию, если её нет
    os.makedirs(output_dir, exist_ok=True)

    print(f"Generating {num_files} synthetic files...")
    print(f"Output directory: {output_dir}\n")

    all_types = list(DATA_GENERATORS.keys())

    for i in range(num_files):
        # Случайное количество колонок (4-12)
        num_cols = random.randint(4, 12)

        # Случайный выбор типов колонок
        col_types = random.sample(all_types, min(num_cols, len(all_types)))

        # Случайное количество строк
        num_rows = random.randint(50, 200)

        # Случайный формат (70% CSV, 30% Excel)
        file_format = "csv" if random.random() < 0.7 else "xlsx"

        # Имя файла
        filename = f"synthetic_{i+1:03d}.{file_format}"
        filepath = os.path.join(output_dir, filename)

        try:
            generate_file(filepath, col_types, num_rows, file_format)
        except Exception as e:
            print(f"Error generating {filename}: {e}")

    print(f"\nDone! Generated {num_files} files in {output_dir}")

if __name__ == "__main__":
    generate_dataset(num_files=40)
