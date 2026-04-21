"""
Генератор синтетических данных для обучения ML модели детекции колонок
"""
import pandas as pd
import numpy as np
import os
from pathlib import Path
import random
from faker import Faker

# Инициализация Faker с русской локалью
fake_ru = Faker('ru_RU')
fake_en = Faker('en_US')


class SyntheticDataGenerator:
    """Генератор синтетических данных для обучения модели"""

    def __init__(self, output_dir: str = "train_data"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(exist_ok=True)

    def generate_email_column(self, n=100):
        """Генерация email колонки"""
        emails = []
        for _ in range(n):
            if random.random() < 0.1:  # 10% пропусков
                emails.append(None)
            else:
                emails.append(fake_ru.email())
        return emails

    def generate_phone_column(self, n=100):
        """Генерация телефонных номеров"""
        phones = []
        formats = [
            lambda: f"+7{random.randint(9000000000, 9999999999)}",
            lambda: f"8-{random.randint(900, 999)}-{random.randint(100, 999)}-{random.randint(10, 99)}-{random.randint(10, 99)}",
            lambda: f"+7 ({random.randint(900, 999)}) {random.randint(100, 999)}-{random.randint(10, 99)}-{random.randint(10, 99)}",
            lambda: f"8{random.randint(9000000000, 9999999999)}",
        ]
        for _ in range(n):
            if random.random() < 0.05:
                phones.append(None)
            else:
                phones.append(random.choice(formats)())
        return phones

    def generate_name_column(self, n=100, field_type="full"):
        """Генерация имён"""
        names = []
        for _ in range(n):
            if random.random() < 0.05:
                names.append(None)
            else:
                if field_type == "first":
                    names.append(fake_ru.first_name())
                elif field_type == "last":
                    names.append(fake_ru.last_name())
                else:  # full
                    names.append(fake_ru.name())
        return names

    def generate_date_column(self, n=100):
        """Генерация дат"""
        dates = []
        formats = [
            lambda d: d.strftime("%d.%m.%Y"),
            lambda d: d.strftime("%Y-%m-%d"),
            lambda d: d.strftime("%d/%m/%Y"),
        ]
        for _ in range(n):
            if random.random() < 0.05:
                dates.append(None)
            else:
                date = fake_ru.date_of_birth(minimum_age=18, maximum_age=80)
                dates.append(random.choice(formats)(date))
        return dates

    def generate_city_column(self, n=100):
        """Генерация городов"""
        cities = []
        for _ in range(n):
            if random.random() < 0.05:
                cities.append(None)
            else:
                cities.append(fake_ru.city())
        return cities

    def generate_address_column(self, n=100):
        """Генерация адресов"""
        addresses = []
        for _ in range(n):
            if random.random() < 0.05:
                addresses.append(None)
            else:
                addresses.append(fake_ru.address())
        return addresses

    def generate_company_column(self, n=100):
        """Генерация названий компаний"""
        companies = []
        for _ in range(n):
            if random.random() < 0.05:
                companies.append(None)
            else:
                prefix = random.choice(["ООО", "ОАО", "ЗАО", "ИП", "ПАО"])
                companies.append(f'{prefix} "{fake_ru.company()}"')
        return companies

    def generate_vin_column(self, n=100):
        """Генерация VIN номеров"""
        vins = []
        chars = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"
        for _ in range(n):
            if random.random() < 0.05:
                vins.append(None)
            else:
                vin = ''.join(random.choice(chars) for _ in range(17))
                vins.append(vin)
        return vins

    def generate_license_plate_column(self, n=100):
        """Генерация госномеров"""
        plates = []
        letters = "АВЕКМНОРСТУХ"
        for _ in range(n):
            if random.random() < 0.05:
                plates.append(None)
            else:
                letter1 = random.choice(letters)
                numbers = random.randint(100, 999)
                letter2 = random.choice(letters)
                letter3 = random.choice(letters)
                region = random.randint(1, 199)
                plates.append(f"{letter1}{numbers}{letter2}{letter3}{region}")
        return plates

    def generate_id_column(self, n=100):
        """Генерация ID"""
        return [i + 1 if random.random() > 0.05 else None for i in range(n)]

    def generate_price_column(self, n=100):
        """Генерация цен"""
        prices = []
        for _ in range(n):
            if random.random() < 0.05:
                prices.append(None)
            else:
                prices.append(round(random.uniform(100, 100000), 2))
        return prices

    def generate_gender_column(self, n=100):
        """Генерация пола"""
        genders = []
        for _ in range(n):
            if random.random() < 0.05:
                genders.append(None)
            else:
                genders.append(random.choice(["М", "Ж", "male", "female", "м", "ж"]))
        return genders

    def generate_position_column(self, n=100):
        """Генерация должностей"""
        positions = ["Директор", "Менеджер", "Бухгалтер", "Программист", "Дизайнер",
                     "Аналитик", "Секретарь", "Юрист", "HR-специалист", "Инженер"]
        return [random.choice(positions) if random.random() > 0.05 else None for _ in range(n)]

    def generate_file(self, file_name: str, column_types: dict, n_rows: int = 100):
        """
        Генерация файла с заданными типами колонок

        Args:
            file_name: имя файла (с расширением .csv или .xlsx)
            column_types: словарь {название_колонки: тип}
            n_rows: количество строк
        """
        data = {}

        generator_map = {
            "email": self.generate_email_column,
            "phone": self.generate_phone_column,
            "first_name": lambda n: self.generate_name_column(n, "first"),
            "last_name": lambda n: self.generate_name_column(n, "last"),
            "full_name": lambda n: self.generate_name_column(n, "full"),
            "date": self.generate_date_column,
            "birthday": self.generate_date_column,
            "city": self.generate_city_column,
            "address": self.generate_address_column,
            "company": self.generate_company_column,
            "vin": self.generate_vin_column,
            "license_plate": self.generate_license_plate_column,
            "id": self.generate_id_column,
            "price": self.generate_price_column,
            "gender": self.generate_gender_column,
            "position": self.generate_position_column,
        }

        for col_name, col_type in column_types.items():
            if col_type in generator_map:
                data[col_name] = generator_map[col_type](n_rows)
            else:
                # Неизвестный тип - генерируем случайные строки
                data[col_name] = [fake_ru.word() if random.random() > 0.1 else None
                                  for _ in range(n_rows)]

        df = pd.DataFrame(data)

        # Сохраняем
        file_path = self.output_dir / file_name
        if file_name.endswith('.csv'):
            df.to_csv(file_path, index=False, encoding='utf-8-sig')
        else:
            df.to_excel(file_path, index=False)

        print(f"Generated: {file_path} ({len(df)} rows, {len(df.columns)} columns)")

    def generate_training_dataset(self, n_files: int = 20):
        """Генерация полного набора данных для обучения"""
        print(f"Generating {n_files} training files...")

        # Определяем различные комбинации колонок
        file_configs = [
            # Файлы с персональными данными
            {
                "email": "email",
                "телефон": "phone",
                "имя": "first_name",
                "фамилия": "last_name",
                "дата_рождения": "birthday",
                "город": "city"
            },
            {
                "E-mail": "email",
                "Моб. телефон": "phone",
                "ФИО": "full_name",
                "Адрес": "address",
                "Должность": "position"
            },
            {
                "user_email": "email",
                "contact_phone": "phone",
                "first_name": "first_name",
                "last_name": "last_name",
                "city": "city",
                "company": "company"
            },
            # Файлы с транспортными данными
            {
                "VIN": "vin",
                "госномер": "license_plate",
                "владелец": "full_name",
                "телефон": "phone",
                "город": "city"
            },
            {
                "vehicle_id": "vin",
                "license_plate": "license_plate",
                "owner_name": "full_name",
                "owner_phone": "phone"
            },
            # Файлы с компаниями
            {
                "компания": "company",
                "ИНН": "id",
                "директор": "full_name",
                "телефон": "phone",
                "адрес": "address",
                "email": "email"
            },
            {
                "organization": "company",
                "phone": "phone",
                "email": "email",
                "city": "city"
            },
            # Смешанные файлы
            {
                "id": "id",
                "name": "full_name",
                "email": "email",
                "phone": "phone",
                "price": "price",
                "gender": "gender"
            },
        ]

        # Генерируем файлы
        for i in range(n_files):
            config = random.choice(file_configs)
            file_format = random.choice(['.csv', '.xlsx'])
            file_name = f"synthetic_data_{i+1}{file_format}"
            n_rows = random.randint(50, 200)

            self.generate_file(file_name, config, n_rows)

        print(f"\nGenerated {n_files} files in {self.output_dir}")
        print(f"Total size: {sum(f.stat().st_size for f in self.output_dir.glob('*')) / 1024:.2f} KB")


def main():
    """Основная функция"""
    print("=" * 60)
    print("SYNTHETIC DATA GENERATOR FOR ML TRAINING")
    print("=" * 60)

    # Создаем генератор
    current_dir = Path(__file__).parent
    train_data_dir = current_dir.parent / "train_data"

    generator = SyntheticDataGenerator(output_dir=str(train_data_dir))

    # Генерируем тренировочный датасет
    generator.generate_training_dataset(n_files=30)

    print("\n" + "=" * 60)
    print("DONE! Now you can run: python train_model.py")
    print("=" * 60)


if __name__ == "__main__":
    main()
