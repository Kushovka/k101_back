from aiogram.fsm.state import State, StatesGroup

class AdminStates(StatesGroup):
    admin_state = State() 

class AdminActionStates(StatesGroup):
    search_user_input = State()
    update_balance_username_input = State()
    update_balance_amount_input = State()
    block_user_input = State()
    deposit_username_input = State()
    deposit_amount_input = State()
    block_user_confirm = State()
    # States for adding entity
    add_entity_phone = State()
    add_entity_first_name = State()
    add_entity_last_name = State()
    add_entity_middle_name = State()
    add_entity_email = State()
    add_entity_age = State()
    add_entity_gender = State()
    add_entity_additional = State()
    add_entity_confirm = State() 