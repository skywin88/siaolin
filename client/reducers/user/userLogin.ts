import {
    CaseReducer,
    createAction,
    createAsyncThunk,
    createSlice,
    PayloadAction,
} from '@reduxjs/toolkit'

import { TokenUser } from 'interfaces'
import { baseUrl, syncLocalWatchHistory } from 'utils'

// Actions
export const loginUser = createAsyncThunk<
    TokenUser,
    { email: string; password: string; cf_turnstile_token?: string }
>(
    'USER_LOGIN',
    async (args) => {
        const { email, password, cf_turnstile_token } = args
        const response = await fetch(`${baseUrl}/api/users/login/`, {
            body: JSON.stringify({
                username: email,
                password: password,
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
                (response.status === 401
                    ? 'Tài khoản hoặc mật khẩu không chính xác. Vui lòng kiểm tra lại!'
                    : response.statusText || 'Đăng nhập không thành công.')
            throw new Error(errorMsg)
        }
        if (typeof window !== 'undefined') {
            try {
                localStorage.setItem('userInfo', JSON.stringify(data))
                if (data?.token) {
                    syncLocalWatchHistory(data.token)
                }
            } catch (err) {
                console.error('Failed to save userInfo to localStorage', err)
            }
        }
        return data as TokenUser
    }
)

export const logout = createAction<void>('LOGOUT')

// State
export interface UserLoginState {
    loading: boolean
    userInfo?: TokenUser
    error?: string
}

const initialUserLoginState: UserLoginState = {
    loading: false,
    userInfo: undefined,
    error: undefined,
}

const userLoginSuccess: CaseReducer<UserLoginState, PayloadAction<TokenUser>> = (
    state,
    action
) => {
    state.loading = false
    state.userInfo = action.payload
    state.error = undefined
    if (typeof window !== 'undefined' && action.payload) {
        try {
            localStorage.setItem('userInfo', JSON.stringify(action.payload))
        } catch (err) {
            console.error('Failed to save userInfo to localStorage', err)
        }
    }
}

const userLogoutSuccess: CaseReducer<UserLoginState, PayloadAction<void>> = (state) => {
    state.userInfo = undefined
    state.error = undefined
    if (typeof window !== 'undefined') {
        try {
            localStorage.removeItem('userInfo')
        } catch (err) {
            console.error('Failed to remove userInfo from localStorage', err)
        }
    }
}

// Slice
export const userLoginSlice = createSlice({
    name: 'userLogin',
    initialState: initialUserLoginState,
    reducers: {
        loginSuccess: userLoginSuccess,
        resetLoginError: (state) => {
            state.error = undefined
        },
    },
    extraReducers: (builder) => {
        builder.addCase(logout, userLogoutSuccess)
        builder.addCase(loginUser.pending, (state) => {
            state.loading = true
            state.userInfo = undefined
            state.error = undefined
        })
        builder.addCase(loginUser.fulfilled, userLoginSuccess)
        builder.addCase(loginUser.rejected, (state, action) => {
            state.loading = false
            state.error = action.error.message
        })
    },
})
