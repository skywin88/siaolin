import {
    createAsyncThunk,
    createSlice,
} from '@reduxjs/toolkit'

import { MovieDetail } from 'interfaces'
import { baseUrl } from 'utils'

export type DetailMovieOptions = {
    retry?: boolean
}

export type DetailMovieThunkArg = string | ({ id: string } & DetailMovieOptions)

const detailMovieThunk = createAsyncThunk<MovieDetail, DetailMovieThunkArg>(
    'MOVIE_DETAIL',
    async (arg) => {
        try {
            const movieId = typeof arg === 'object' && arg !== null ? arg.id : arg
            const isRetry = typeof arg === 'object' && arg !== null ? Boolean(arg.retry) : false
            const cleanId = String(movieId).trim()
            const query = isRetry ? `?retry=1&_t=${Date.now()}` : ''
            const response = await fetch(
                `${baseUrl}/api/movies/${encodeURIComponent(cleanId)}/${query}`,
                isRetry ? { cache: 'no-store' } : undefined
            )
            const data = await response.json().catch(() => null)
            if (!response.ok || !data) {
                const errMsg =
                    data?.detail ||
                    data?.message ||
                    (response.status === 404
                        ? 'Phim không tồn tại hoặc đã bị gỡ.'
                        : `Lỗi kết nối máy chủ (${response.status || '500'})`)
                throw new Error(errMsg)
            }
            return data as MovieDetail
        } catch (err: any) {
            throw new Error(err?.message || 'Không thể tải thông tin phim lúc này.')
        }
    }
)

export const detailMovie = Object.assign(
    (id: DetailMovieThunkArg, options?: DetailMovieOptions) => {
        if (typeof id === 'string' && options) {
            return detailMovieThunk({ id, retry: options.retry })
        }
        return detailMovieThunk(id)
    },
    detailMovieThunk
)

export type MovieDetailState = {
    loading: boolean
    movie?: MovieDetail
    error?: string
}

const initialMovieDetailState: MovieDetailState = {
    loading: false,
}

export const movieDetailSlice = createSlice({
    name: 'movieDetail',
    initialState: initialMovieDetailState,
    reducers: {
        resetMovieDetail: (state) => {
            state.loading = false
            state.movie = undefined
            state.error = undefined
        },
    },
    extraReducers: (builder) => {
        builder.addCase(detailMovie.pending, (state) => {
            state.loading = true
            state.error = undefined
        })
        builder.addCase(detailMovie.fulfilled, (state, { payload }) => {
            state.loading = false
            state.movie = payload
            state.error = undefined
        })
        builder.addCase(detailMovie.rejected, (state, action) => {
            state.loading = false
            state.error = action.error.message || 'Không thể tải thông tin phim.'
        })
    }
})