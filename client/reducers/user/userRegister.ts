import {
    createAsyncThunk,
    createSlice,
} from '@reduxjs/toolkit'

import { TokenUser } from 'interfaces'
import { userLoginSlice, logout } from './userLogin'
import { baseUrl } from 'utils'

// Actions
export const registerUser = createAsyncThunk<
    TokenUser,
    { name: string; email: string; password: string; cf_turnstile_token?: string }
>('USER_REGISTER', async (args, thunkAPI) => {
    const { name, email, password, cf_turnstile_token } = args
    const response = await fetch(`${baseUrl}/api/users/register/`, {
        body: JSON.stringify({
            email,
            password,
            name,
            cf_turnstile_token: (cf_turnstile_token || '').trim(),
        }),
        headers: { 'Content-Type': 'application/json' },
        method: 'POST',
        cache: 'no-store',
    })
    const data = await response.json().catch(() => ({}))
    if (!response.ok) {
        const errorMsg =
            data?.detail ||
            data?.message ||
            (response.statusText || 'Đăng ký không thành công.')
        throw new Error(errorMsg)
    }
    const user = data as TokenUser
    if (typeof window !== 'undefined') {
        try {
            localStorage.setItem('userInfo', JSON.stringify(user))
        } catch (err) {
            console.error('Failed to save userInfo to localStorage', err)
        }
    }
    thunkAPI.dispatch(userLoginSlice.actions.loginSuccess(user))
    return user
})

// State
export interface UserRegisterState {
    loading: boolean
    userInfo?: TokenUser
    error?: string
}

const initialUserRegisterState: UserRegisterState = {
    loading: false,
    userInfo: undefined,
    error: undefined,
}

// Slice
export const userRegisterSlice = createSlice({
    name: 'userRegister',
    initialState: initialUserRegisterState,
    reducers: {
        resetRegisterError: (state) => {
            state.error = undefined
        },
    },
    extraReducers: (builder) => {
        builder.addCase(logout, (state) => {
            state.userInfo = undefined
            state.error = undefined
        })
        builder.addCase(registerUser.pending, (state) => {
            state.loading = true
            state.userInfo = undefined
            state.error = undefined
        })
        builder.addCase(registerUser.fulfilled, (state, { payload }) => {
            state.loading = false
            state.userInfo = payload
            state.error = undefined
        })
        builder.addCase(registerUser.rejected, (state, action) => {
            state.loading = false
            state.error = action.error.message
        })
    },
})