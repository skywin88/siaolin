import {
    createAsyncThunk,
    createSlice,
} from '@reduxjs/toolkit'

import { Movie, MovieList } from 'interfaces'
import { baseUrl } from 'utils'

export const listMovies = createAsyncThunk<
    MovieList,
    { keyword: string, pageNumber?: number }
>('MOVIE_LIST', async (args) => {
    const { keyword } = args
    const pageNumber = args.pageNumber ?? 1
    const params = new URLSearchParams({
        keyword: keyword ?? '',
        page: String(pageNumber),
    })
    const response = await fetch(`${baseUrl}/api/movies/?${params.toString()}`, {
        cache: 'no-store',
    })
    const data = await response.json().catch(() => ({}))
    if (!response.ok) {
        throw new Error(data?.detail || data?.message || response.statusText || 'Lỗi tải danh sách phim')
    }
    return data as MovieList
})

export type MovieListState = {
    loading: boolean
    movies: Movie[]
    error?: string
    page: number
    pages: number
}

const initialMovieListState: MovieListState = {
    loading: false,
    movies: [],
    page: 1,
    pages: 1,
}

export const movieListSlice = createSlice({
    name: 'movieList',
    initialState: initialMovieListState,
    reducers: {},
    extraReducers: (builder) => {
        builder.addCase(listMovies.pending, (state) => {
            state.loading = true
            state.error = undefined
            state.movies = []
            state.page = 1
            state.pages = 1
        })
        builder.addCase(listMovies.fulfilled, (state, { payload }) => {
            state.loading = false
            state.movies = payload.movies
            state.pages = payload.pages
            state.page = payload.page
        })
        builder.addCase(listMovies.rejected, (state, action) => {
            state.loading = false
            state.error = action.error.message
        })
    }
})